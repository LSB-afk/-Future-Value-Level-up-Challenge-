"""Server-issued evidence IDs that bind values read from a registry document to one property.

The browser keeps only the random ID. A verdict request that presents the ID gets the values the
server read from the document; values or source labels typed in the browser stay "input".
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager

from document_requests import DocumentRequestError, _address_key, private_db_file

LIFETIME_SECONDS = 7 * 86400
MAX_ROWS = 20000
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
# 제공기관 열람본과 사용자가 올린 PDF를 구분한다. 업로드 PDF는 형식만 대조했고 진위는 확인하지 않았다.
SOURCE_LABEL_KEYS = {"hyphen": "registry", "uploaded_pdf": "registryUpload"}
# 요약표에서 읽은 갑구·을구 권리. 문서가 yes/no를 말한 것만 덮어쓰고 unknown은 화면 입력을 그대로 둔다.
RIGHT_KEYS = ("trust", "seizure", "auction", "leaseRegistration")


@contextmanager
def _db():
    conn = sqlite3.connect(private_db_file("evidence.sqlite3"), timeout=5)
    try:
        conn.execute("PRAGMA secure_delete=ON")  # 지운 근거가 DB 파일의 빈 공간에 남지 않게 0으로 덮는다
        conn.execute("""CREATE TABLE IF NOT EXISTS evidence (
            key TEXT PRIMARY KEY, kind TEXT NOT NULL, address TEXT NOT NULL,
            document TEXT NOT NULL, detail TEXT NOT NULL, expires INTEGER NOT NULL)""")
        try:
            with conn:  # 만료된 근거는 새 발급이 없어도 저장소를 열 때마다 지운다(서류 요청 저장소와 같은 방식)
                conn.execute("DELETE FROM evidence WHERE expires <= ?", (int(time.time()),))
        except sqlite3.Error:
            pass  # 지금 못 지워도 조회는 만료 조건으로 걸러진다. 다음에 열 때 다시 지운다
        yield conn
    finally:
        conn.close()


def _key(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_registry(result, document_hash):
    """Return an evidence ID for a registry reading that passed every automatic check, else None.

    The document hash is kept as an audit record of which file produced the values."""
    if result.get("reviewRequired") is not False or result.get("mortgageMax10k") is None or not result.get("issuedAt"):
        return None
    rights = result.get("rights") if isinstance(result.get("rights"), dict) else {}
    detail = {"mortgageMax10k": result["mortgageMax10k"], "issuedAt": result["issuedAt"],
              "source": result.get("source") or "uploaded_pdf",
              "rights": {k: rights[k] for k in RIGHT_KEYS if rights.get(k) in ("yes", "no", "unknown")}}
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with _db() as conn, conn:
        conn.execute("DELETE FROM evidence WHERE key IN (SELECT key FROM evidence ORDER BY expires DESC LIMIT -1 OFFSET ?)",
                     (MAX_ROWS - 1,))
        conn.execute("INSERT INTO evidence VALUES (?,?,?,?,?,?)",
                     (_key(token), "registry", _address_key(result.get("address") or ""), document_hash,
                      json.dumps(detail), now + LIFETIME_SECONDS))
    return token


def resolve_registry(token, address):
    """(values, None) for a live ID issued for this address, else (None, reason)."""
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return None, "등기 근거 번호 형식 오류"
    with _db() as conn:
        row = conn.execute("SELECT address, detail FROM evidence WHERE key=? AND kind='registry' AND expires>?",
                           (_key(token), int(time.time()))).fetchone()
    if row is None:
        return None, "등기 근거 만료 또는 없음 · 등기부 재대조 필요"
    if not isinstance(address, str) or row[0] != _address_key(address):
        return None, "다른 주소의 등기 근거"
    return json.loads(row[1]), None


def apply_registry(payload, token):
    """Replace registry amount/date with the server-held reading. Returns (payload, info for the response)."""
    if not token:
        return payload, None
    try:
        values, reason = resolve_registry(token, (payload.get("property") or {}).get("address", ""))
    except (sqlite3.Error, DocumentRequestError, OSError):
        # Fail closed: without the stored reading, typed values stay "input".
        values, reason = None, "등기 근거 확인 실패 · 잠시 후 재시도"
    if values is None:
        return payload, {"status": "rejected", "reason": reason}
    registry = dict(payload.get("registry") or {})
    typed_amount, typed_date = registry.get("mortgageMax10k"), registry.get("issuedAt")
    replaced = ((typed_amount not in (None, "") and _as_float(typed_amount) != values["mortgageMax10k"])
                or (typed_date not in (None, "") and typed_date != values["issuedAt"]))
    label = SOURCE_LABEL_KEYS.get(values["source"], "registryUpload")
    registry.update(mortgageMax10k=values["mortgageMax10k"], issuedAt=values["issuedAt"],
                    mortgageSource=label, dateSource=label)
    rights = values.get("rights") or {}  # 권리 판독 전에 발급한 근거에는 없다
    if not _fresh(values.get("issuedAt")):
        rights = {}  # 열람한 지 30일이 지난 등기부의 갑구는 서류 근거로 쓰지 않는다(근저당과 같은 기준)
    applied, conflicts = [], []
    for key in RIGHT_KEYS:
        if rights.get(key) not in ("yes", "no"):
            continue
        if registry.get(key) == "yes" and rights[key] == "no":
            conflicts.append(key)  # 입력한 '있음'은 서류의 '없음'으로 지우지 않는다(위험 쪽 우선)
            continue
        applied.append(key)
        replaced = replaced or registry.get(key) not in (None, "", rights[key])
        registry[key] = rights[key]
    if applied:
        registry["rightsSource"] = label
        registry["rightsKeys"] = ",".join(applied)  # 판정 엔진은 이 항목만 등기부 근거로 본다
    return {**payload, "registry": registry}, {
        "status": "applied", "source": values["source"], "issuedAt": values["issuedAt"],
        "mortgageMax10k": values["mortgageMax10k"], "replacedTypedValues": replaced,
        "rightsApplied": applied, "rightsConflicts": conflicts}


def _fresh(issued_at) -> bool:
    from datetime import date, datetime

    from jeonse_verdict import REGISTRY_FRESH_DAYS
    try:
        issued = datetime.strptime(str(issued_at)[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    return 0 <= (date.today() - issued).days <= REGISTRY_FRESH_DAYS


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
