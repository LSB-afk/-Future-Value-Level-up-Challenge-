"""Private, same-origin JSON endpoints for the precontract document workflow."""
from __future__ import annotations

import base64
import binascii
import hmac
import os
import secrets
from contextlib import ExitStack
from http import HTTPStatus
from ipaddress import ip_address
from urllib.parse import urlsplit

import request_guard


PREFIXES = ("/api/document-requests/", "/api/registry/", "/api/document-checks/", "/api/identity/", "/api/building-register/")
UPLOAD_PATHS = {"/api/registry/upload", "/api/document-requests/submit", "/api/document-checks/read"}
MAX_UPLOAD_JSON = 6 * 1024 * 1024
MAX_PDF_BYTES = 4 * 1024 * 1024


def private_api(path):
    return path.startswith(PREFIXES) or path == "/api/jeonse-verdict"


def accepts_json(handler):
    # A cross-site HTML form must never be able to submit a file or trigger a fee.
    if handler.headers.get_content_type() != "application/json":
        handler.send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"ok": False, "error": "JSON 요청 필요"})
        return False
    origin = handler.headers.get("Origin")
    valid_origin = True
    if origin:
        try:
            parsed = urlsplit(origin)
            valid_origin = parsed.scheme in {"http", "https"} and parsed.netloc == handler.headers.get("Host")
        except ValueError:
            valid_origin = False
    if not valid_origin or handler.headers.get("Sec-Fetch-Site") == "cross-site":
        handler.send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "핏홈 화면에서 재요청 필요"})
        return False
    return True


def read_pdf(payload):
    encoded = payload.get("fileBase64")
    if not isinstance(encoded, str) or len(encoded) > ((MAX_PDF_BYTES + 2) // 3) * 4:
        raise ValueError("4MB 이하 PDF 파일 선택 필요")
    try:
        pdf = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("PDF 파일 판독 불가") from exc
    if len(pdf) > MAX_PDF_BYTES or not pdf.startswith(b"%PDF-"):
        raise ValueError("4MB 이하 PDF 파일 선택 필요")
    return pdf


def _provider_access(handler, token_env, header):
    # This prototype has no merchant/customer authentication to authorize provider fees.
    # Never spend the configured merchant balance through a publicly reachable endpoint.
    gateway_key = os.environ.get(token_env)
    if gateway_key and hmac.compare_digest(gateway_key.encode(), handler.headers.get(header, "").encode()):
        return True
    # 로컬 점검용 루프백 예외는 운영자가 켰을 때만 쓴다. 같은 서버의 역방향 프록시(nginx 기본 설정)를
    # 거친 외부 요청도 루프백·localhost로 보이므로, 기본값은 거절이다(보안 감사 2026-12-19).
    if os.environ.get("FITHOME_LOCAL_PROVIDER_ACCESS") != "1":
        return False
    host = urlsplit("//" + handler.headers.get("Host", "")).hostname
    return (ip_address(handler.client_address[0]).is_loopback and host in {"localhost", "127.0.0.1", "::1"}
            and not any(handler.headers.get(name) for name in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host")))


def _with_registry_evidence(result):
    """Attach a server-held evidence ID; the document hash itself is not sent to the browser."""
    import sqlite3
    from document_requests import DocumentRequestError, redact_lines
    from evidence_store import issue_registry
    document_hash = result.pop("documentHash", None)
    # 화면으로 돌려주는 원문 줄은 브라우저 저장소에 남는다. 주민등록번호·전화번호·이메일 형식은 가려서 보낸다.
    for name in ("evidence", "rightsEvidence"):
        if isinstance(result.get(name), list):
            rows = [row for row in result[name] if isinstance(row, dict) and isinstance(row.get("text"), str)]
            for row, text in zip(rows, redact_lines([row["text"] for row in rows])):
                row["text"] = text
    try:
        token = issue_registry(result, document_hash) if document_hash else None
    except (sqlite3.Error, DocumentRequestError, OSError):
        # 유료 조회는 이미 끝났다. 근거 번호 없이 결과를 돌려주면 값은 '입력값'으로만 쓰인다.
        token = None
    return {**result, "evidenceId": token} if token else result


def handle_post(handler, path):
    from document_requests import (DocumentRequestError, create_request, get_recipient,
                                   get_request, review_request, submit_document)
    from registry_lookup import RegistryError, fetch_registry, read_registry_pdf, registry_status, search_registry
    from identity_verification import require_verified

    document_routes = {
        "/api/document-requests/create": create_request,
        "/api/document-requests/recipient": get_recipient,
        "/api/document-requests/status": get_request,
        "/api/document-requests/submit": submit_document,
        "/api/document-requests/review": review_request,
    }

    upload = ExitStack()
    try:
        if not accepts_json(handler):
            return
        if path in UPLOAD_PATHS:
            # 업로드 한 건이 메모리 수십 MB와 PDF 판독 자리를 쓴다. 본문을 읽기 전에 동시 처리 수를 묶는다.
            upload.enter_context(request_guard.upload_slot(handler))
        limit = MAX_UPLOAD_JSON if path in UPLOAD_PATHS else 64 * 1024
        payload = handler.read_json_body(max_bytes=limit)
        if path in document_routes:
            if path == "/api/document-requests/create":
                require_verified(payload)  # 본인인증 기관이 연결된 서버에서만 같은 매물의 인증을 요구한다.
            result = document_routes[path](payload)
        elif path == "/api/document-requests/extend":
            from document_requests import extend_request
            result = extend_request(payload)
        elif path == "/api/document-checks/read":
            from document_checks import read_document_pdf
            result = read_document_pdf(payload.get("kind"), payload.get("address"), read_pdf(payload))
        elif path in {"/api/building-register/status", "/api/building-register/lookup"}:
            from building_register import building_status, lookup_building
            result = building_status() if path.endswith("/status") else lookup_building(payload.get("address"))
        elif path in {"/api/identity/status", "/api/identity/start", "/api/identity/confirm"}:
            from identity_verification import identity_status, start_verification, confirm_verification
            if not _provider_access(handler, "FITHOME_IDENTITY_GATEWAY_TOKEN", "X-FitHome-Identity-Gateway"):
                reason = "이 서버에 본인확인기관 미연결"
                if path != "/api/identity/status":
                    handler.send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": reason})
                    return
                result = {"available": False, "status": "unavailable", "reason": reason}
            else:
                identity_routes = {"/api/identity/status": identity_status, "/api/identity/start": start_verification,
                                   "/api/identity/confirm": confirm_verification}
                result = identity_routes[path](payload)
        elif path == "/api/registry/upload":
            result = _with_registry_evidence(read_registry_pdf(payload.get("address", ""), read_pdf(payload)))
        elif path in {"/api/registry/status", "/api/registry/search", "/api/registry/fetch"}:
            if not _provider_access(handler, "FITHOME_REGISTRY_GATEWAY_TOKEN", "X-FitHome-Gateway"):
                reason = "이 서버에서 유료 등기 조회 사용 불가. 등기 PDF 제출 가능"
                if path != "/api/registry/status":
                    handler.send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": reason})
                    return
                result = {"available": False, "provider": "Hyphen", "reason": reason}
            elif path == "/api/registry/status":
                result = registry_status()
            elif path == "/api/registry/search":
                result = search_registry(payload.get("address", ""))
            else:
                require_verified(payload)
                # 요청 번호를 보내지 않는 화면도 호출 기록과 일일 상한은 적용받는다(재시도 재생만 빠진다).
                key = payload.get("idempotencyKey") or secrets.token_urlsafe(24)
                result = _with_registry_evidence(fetch_registry(payload.get("address", ""), payload.get("propertyId", ""),
                                                                confirm_charge=payload.get("confirmCharge") is True,
                                                                idempotency_key=key))
        else:
            handler.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "미지원 서류 요청"})
            return
        handler.send_json(HTTPStatus.OK, {"ok": True, **result})
    except request_guard.Busy:
        handler.send_json(HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "다른 서류 처리 중 · 잠시 후 재제출"})
    except DocumentRequestError as exc:
        handler.send_json(exc.status, {"ok": False, "error": str(exc)})
    except RegistryError as exc:
        handler.send_json(exc.http_status, {"ok": False, "error": str(exc)})
    except (ValueError, TypeError, RecursionError):
        handler.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "주소·파일 형식 확인 필요"})
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception as exc:
        # Token, document text and provider payloads must not be exposed in diagnostics: 종류와 위치만 남긴다.
        request_guard.log_failure(handler, exc)
        handler.send_json(HTTPStatus.INTERNAL_SERVER_ERROR,
                          {"ok": False, "error": "서류 처리 실패 · 잠시 후 재시도"})
    finally:
        upload.close()
