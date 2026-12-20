"""공개 배포용 요청 보호. 표준 라이브러리만 쓴다.

접속자 구분, 요청 수 제한, 동시 연결·업로드 제한, 공통 보안 헤더, 본문 수신 시간 제한, 보안 이벤트 기록을 한곳에 둔다.

접속자별 한도는 한 사람의 실제 사용량(분당 API 80건 안팎)보다 넉넉하게, 비용이 큰 기능만 좁게 잡았다.
한 IP를 여러 명이 같이 쓰는 자리(강의실·행사)에서는 FITHOME_RATE_SCALE로 접속자별 한도를 배수로 늘린다.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import socket
import sys
import threading
import time
import traceback
import urllib.error
from collections import deque
from contextlib import contextmanager
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from ipaddress import ip_address, ip_network
from urllib.parse import quote, unquote, urlsplit

IDLE_TIMEOUT_SECONDS = 15  # 수신·송신이 한 번에 이보다 오래 멈추면 연결을 끊는다
HEADER_SECONDS = 10  # 요청 줄과 헤더는 연결 후 이 시간 안에 다 와야 한다
MIN_BODY_BYTES_PER_SECOND = 64 * 1024  # 본문은 이 속도보다 느리게 보내면 끊는다(느린 전송으로 자리 차지 방지)
DISCARD_BYTES = 8 * 1024 * 1024  # 읽기 전에 거절한 요청의 본문은 이만큼, 아래 시간 안에서만 읽어 버린다
DISCARD_SECONDS = 2
MAX_CONNECTIONS = 128  # 동시에 처리하는 연결 수. 넘으면 바로 503으로 답한다
MAX_CONNECTIONS_PER_PEER = 32  # 프록시 없이 직접 받을 때 한 주소가 잡을 수 있는 연결 수
REFUSED_LINGER_SECONDS = 0.3  # 503을 쓴 연결은 이만큼 열어 두었다가 닫는다(바로 닫으면 접속자가 답 대신 연결 오류를 본다)
MAX_REFUSED_LINGERING = 64
UPLOAD_SLOTS = 4  # 동시에 읽는 업로드 수. 업로드 한 건이 메모리를 수십 MB까지 쓴다
UPLOAD_SLOTS_PER_CLIENT = 2
# 프로세스별 첫 호출부터 24시간 동안의 상한이다. 서버가 재시작되면 초기화된다.
AGENT_DAILY_LIMIT = 200  # AI 상담 (FITHOME_DAILY_AGENT)
# 운영 기본값이다. 실제 키에 배정된 한도에 맞춰 설정한다.
MOLIT_DAILY_CALLS = 5_000  # 매매·전월세 합산, 페이지마다 1건
PUBLIC_PRICE_DAILY_CALLS = 1_000  # 연도별 공시가격
BUILDING_DAILY_CALLS = 1_000  # 건축HUB 표제부, 상세 화면과 서류 조회 합산
# Kakao 로컬 API 무료 한도는 주소·키워드·카테고리 검색 각각 하루 100,000건, 전체 API 합쳐 한 달 3,000,000건이다
# (developers.kakao.com 쿼터 안내, 2026-12 확인). 아래 셋을 다 써도 하루 70,000건이라 두 한도 안에 든다.
KAKAO_DAILY_CALLS = 30_000  # 주변 시설 조회가 Kakao를 부르는 횟수 (FITHOME_DAILY_KAKAO)
KAKAO_SEARCH_DAILY_CALLS = 20_000  # 주소→좌표·지번 변환이 Kakao를 부르는 횟수 (FITHOME_DAILY_KAKAO_SEARCH)
# 자동완성은 글자마다 불러 양이 많다. 따로 세어, 자동완성이 다 써도 주소→좌표 조회(추천 계산·건축물대장)는 막히지 않게 한다.
KAKAO_SUGGEST_DAILY_CALLS = 20_000  # 주소 자동완성이 Kakao를 부르는 횟수 (FITHOME_DAILY_KAKAO_SUGGEST)
# 경로 API는 제공사 무료 한도를 기본값으로 둔다(각 제공사 요금 안내, 2026-12 확인). 넘는 호출은 제공사가 거절하므로 보내지 않고
# 거리 기반 추정으로 답한다. 요청 수가 아니라 바깥으로 나간 호출 수를 센다. 유료 요금제를 쓰면 환경 변수로 올린다.
ODSAY_DAILY_CALLS = 30  # ODsay 대중교통 길찾기, Basic 요금제 (FITHOME_DAILY_ODSAY)
TMAP_TRANSIT_DAILY_CALLS = 10  # TMAP 대중교통, 무료체험 (FITHOME_DAILY_TMAP_TRANSIT)
TMAP_DAILY_CALLS = 1_000  # TMAP 자동차·보행자 경로안내, Free 요금제 (FITHOME_DAILY_TMAP)
MINUTE, HOUR, DAY = 60, 3600, 86400

# 이름: ((횟수, 초), ...) — 접속자별 한도
# 주변 시설·안전 시설·CCTV·대기질은 화면이 단지 하나를 열 때 한 번씩 같이 부르므로 따로 센다. 캐시에 없으면 외부 API를 부른다(많게는 수십 번).
_PLACES = ((20, MINUTE), (200, HOUR))
LIMITS = {
    "chat": ((8, MINUTE), (30, DAY)),  # AI 상담: 호출마다 과금. 몇 사람이 전체 하루 상한을 다 쓰지 못하게 하루치를 좁게 둔다
    "upload": ((10, MINUTE), (60, HOUR)),  # PDF 판독: 건당 CPU 최대 6초
    "create": ((6, 10 * MINUTE), (30, DAY)),  # 서류 요청 생성: 전체 1,000건 상한을 한 사람이 채우지 못하게
    "feedback": ((5, 10 * MINUTE), (20, DAY)),  # 제보 작성: 판정에 '주의' 신호로 반영된다
    "ledger": ((10, MINUTE), (60, HOUR)),  # 건축물대장 조회: 건당 Kakao 1번 + 건축HUB 1번(캐시 없음)
    "soc": _PLACES,
    "safety": _PLACES,
    "cctv": _PLACES,
    "air": _PLACES,
    "ranking": ((30, MINUTE), (300, HOUR)),  # 추천 계산: 단지 전체를 다시 채점한다(건당 CPU 0.2초)
    "suggest": ((120, MINUTE), (3000, DAY)),  # 주소 자동완성: 글자를 칠 때마다 부른다(Kakao 0~2번)
    "geo": ((60, MINUTE), (1500, DAY)),  # 주소→좌표·경로: 요청마다 Kakao·TMAP을 1~2번 부른다(캐시 없음)
    "lookup": ((120, MINUTE),),  # 매물 상세: 실거래 API를 부르지만 월 단위로 캐시된다
    "apartments": ((60, MINUTE), (900, HOUR)),
    "agent_status": ((30, MINUTE),),
    "documents": ((60, MINUTE),),
    "asset": ((600, 10 * MINUTE),),  # 100KB 넘는 정적 파일(첫 방문 한 번에 다섯 개쯤 받는다)
    "general": ((900, MINUTE),),  # 모든 요청
}
_POST_LIMIT = {
    "/api/jeonse-verdict": "lookup",
    "/api/document-requests/status": "documents",
    "/api/document-requests/recipient": "documents",
    "/api/document-requests/review": "documents",
    "/api/document-requests/extend": "documents",
    "/api/agent-chat": "chat",
    "/api/document-requests/create": "create",
    "/api/property-feedback": "feedback",
    "/api/registry/upload": "upload",
    "/api/document-requests/submit": "upload",
    "/api/document-checks/read": "upload",
    "/api/building-register/lookup": "ledger",
}
_GET_LIMIT = {
    "/api/apartments": "apartments",
    "/api/agent-status": "agent_status",
    "/api/kakao-soc": "soc",
    "/api/kakao-safety": "safety",
    "/api/public-cctv": "cctv",
    "/api/seoul-air": "air",
    "/api/apartment-recommendations": "ranking",
    "/api/recommendations": "ranking",
    "/api/geocode": "geo",
    "/api/location-suggestions": "suggest",
    "/api/commute-route": "geo",
    "/api/property-detail": "lookup",
    "/api/property-agent": "lookup",
}

# script-src는 버전까지 고정한 경로만 허용한다. 화면 템플릿의 style 속성 때문에 style-src에는 'unsafe-inline'이 필요하다.
_LEAFLET = "https://unpkg.com/leaflet@1.9.4/ https://unpkg.com/leaflet.markercluster@1.5.3/"
APP_CSP = "; ".join((
    "default-src 'self'",
    f"script-src 'self' {_LEAFLET} https://unpkg.com/lucide@0.468.0/ https://cdn.portone.io/",
    f"style-src 'self' 'unsafe-inline' {_LEAFLET} https://cdn.jsdelivr.net/gh/orioncactus/",
    "font-src 'self' https://cdn.jsdelivr.net/gh/orioncactus/",
    "img-src 'self' data: https://tile.openstreetmap.org https://*.tile.openstreetmap.org https://unpkg.com/leaflet@1.9.4/",
    # 본인인증(PortOne) 창이 쓰는 주소는 계약 전이라 실제 흐름으로 확인하지 못했다. 스크립트 외에는 HTTPS 전체를 허용한다.
    "connect-src 'self' https:",
    "frame-src https:",
    "object-src 'none'",
    "base-uri 'none'",
    "frame-ancestors 'none'",
))
LANDLORD_CSP = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
API_CSP = "default-src 'none'; frame-ancestors 'none'"


def _on_app_service() -> bool:
    return bool(os.environ.get("WEBSITE_SITE_NAME"))


def behind_proxy() -> bool:
    """전달 헤더를 믿어도 되는 환경인지: Azure App Service이거나 운영자가 프록시 뒤라고 밝힌 경우."""
    return _on_app_service() or os.environ.get("FITHOME_TRUST_PROXY") == "1"


def _network_key(raw: str) -> str:
    """'1.2.3.4:5678'·'[2001:db8::1]:443' 같은 값에서 주소만 뽑는다. IPv6는 /64 단위로 묶는다."""
    text = raw.strip()
    if text.startswith("["):
        text = text[1:].split("]", 1)[0]
    elif text.count(":") == 1:
        text = text.split(":", 1)[0]
    try:
        address = ip_address(text)
    except ValueError:
        try:
            address = ip_address(text.rsplit(":", 1)[0])  # 대괄호 없이 포트가 붙은 IPv6
        except ValueError:
            return ""
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ip_network((address, 64), strict=False).network_address) + "/64"
    return str(address)


def request_path(handler) -> str:
    """요청 주소의 경로. 요청 줄을 읽기 전이거나 주소가 깨졌으면 빈 문자열.

    서버(라우터)도 같은 urlsplit으로 경로를 읽는다. 둘의 해석이 갈리면(예: 경로 끝의 ';x'를 한쪽만 떼어 내면)
    기능별 한도와 화면별 보안 헤더를 비켜 갈 수 있다."""
    try:
        return urlsplit(getattr(handler, "path", "") or "").path
    except ValueError:
        return ""


def client_id(handler) -> str:
    """요청 수를 세는 단위. 프록시 뒤가 아니면 접속자가 보낸 전달 헤더는 무시한다."""
    headers = getattr(handler, "headers", None)
    forwarded = ""
    if headers is not None and behind_proxy():
        # 프록시는 실제 접속 주소를 X-Forwarded-For 맨 뒤에 붙인다. 앞쪽 값은 접속자가 지어낼 수 있다.
        forwarded = (headers.get("X-Forwarded-For") or "").rsplit(",", 1)[-1]
        if _on_app_service():
            # App Service 프런트엔드는 client-ip 헤더를 항상 덮어쓴다(접속자가 지어낼 수 없다). 이 값을 먼저 쓴다.
            forwarded = headers.get("client-ip") or forwarded
    peer = handler.client_address[0]
    return _network_key(forwarded) or _network_key(peer) or peer


class _Windows:
    """고정 구간 카운터. 키가 너무 많아지면 만료된 것부터 버린다."""

    MAX_KEYS = 50_000

    def __init__(self):
        self._lock = threading.Lock()
        self._slots: dict[tuple, list[float]] = {}

    def take(self, key: tuple, limit: float, window: float) -> float:
        """통과면 0, 막히면 다시 받을 때까지 남은 초."""
        now = time.monotonic()
        with self._lock:
            slot = self._slots.get(key)
            if slot is None or slot[0] <= now:
                if len(self._slots) >= self.MAX_KEYS:
                    self._slots = {k: v for k, v in self._slots.items() if v[0] > now}
                    if len(self._slots) >= self.MAX_KEYS:
                        self._slots.clear()  # 메모리를 지키는 쪽을 택한다. 이때 한도가 한 번 풀린다
                self._slots[key] = [now + window, 1]
                return 0.0
            if slot[1] >= limit:
                return slot[0] - now
            slot[1] += 1
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._slots.clear()


_windows = _Windows()
# 하루 전체 상한은 따로 센다. 접속 주소를 수만 개로 바꿔 접속자별 표를 넘치게 해도 이 상한은 풀리지 않는다.
_budgets = _Windows()


def _scale() -> float:
    try:
        return max(0.1, float(os.environ.get("FITHOME_RATE_SCALE") or 1))
    except ValueError:
        return 1.0


def log_event(event: str, handler=None, **fields) -> None:
    """보안 이벤트를 표준 오류에 한 줄 JSON으로 남긴다. 본문·토큰·쿼리 문자열은 남기지 않는다."""
    record = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **fields}
    client = client_id(handler) if handler is not None else ""
    if _windows.take(("log", event, client, json.dumps(fields, sort_keys=True, default=str)), 1, MINUTE):
        return  # 같은 접속자의 같은 이벤트는 1분에 한 줄만(기록 폭주 방지)
    if handler is not None:
        record.update(client=client, method=getattr(handler, "command", None), path=request_path(handler)[:120])
    print(json.dumps(record, ensure_ascii=False), file=sys.stderr, flush=True)


def log_failure(handler, exc: BaseException, event: str = "server_error") -> None:
    """예상 못 한 오류는 종류와 위치만 남긴다. 오류 문구에는 외부 API 주소나 입력값이 섞일 수 있다."""
    frames = [f"{frame.filename.rsplit('/', 1)[-1]}:{frame.lineno}" for frame in traceback.extract_tb(exc.__traceback__)[-4:]]
    log_event(event, handler, error=type(exc).__name__, where=frames)


class PublicError(ValueError):
    """화면 안내용으로 작성한 오류. 외부 응답이나 내부 예외 원문은 넣지 않는다."""


def public_error(exc: BaseException, fallback: str = "요청 값 형식 오류") -> str:
    return _hide_secrets(str(exc))[:200] if isinstance(exc, PublicError) else fallback


def _hide_secrets(text: str) -> str:
    """설정된 키 값이 문구에 섞여 있으면 가린다. 외부 API가 오류 안내에 요청 주소를 되돌려 주는 경우에 대비한다."""
    for name, value in os.environ.items():
        if len(value) >= 8 and name.endswith(("KEY", "SECRET", "TOKEN", "_PW")):
            for form in {value, quote(value, safe="")}:
                text = text.replace(form, "[키 가림]")
    return text


def upstream_error(exc: BaseException) -> str:
    """외부 API 호출이 실패한 사유를 응답에 실을 짧은 문구로 바꾸고, 종류와 위치는 서버 기록에 남긴다.

    파이썬 오류 원문("<urlopen error [Errno -3] ...>")에는 내부 주소·오류 번호가 섞일 수 있다. 상태 코드와 실패 종류만 남긴다."""
    log_failure(None, exc, "upstream_error")
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, (OSError, http.client.HTTPException)):  # 연결 실패, 이름 풀이 실패, 시간 초과
        return "연결 실패"
    return public_error(exc, "응답 처리 실패")


def reject(handler, status, message: str, retry_after: float | None = None) -> None:
    body = json.dumps({"ok": False, "error": message}, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    if retry_after:
        handler.send_header("Retry-After", str(int(retry_after) + 1))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def allow(handler, name: str) -> bool:
    """접속자별 한도 안이면 True. 넘으면 429를 보내고 False."""
    client, scale = client_id(handler), _scale()
    for limit, window in LIMITS[name]:
        wait = _windows.take((name, window, client), limit * scale, window)
        if wait:
            log_event("rate_limited", handler, limit=name)
            reject(handler, HTTPStatus.TOO_MANY_REQUESTS, "요청이 많아요 · 잠시 후 다시 시도", wait)
            return False
    return True


def within_daily_budget(name: str, default: int) -> float:
    """외부 서비스의 프로세스별 24시간 사용량 상한. 접속자 전체가 공유한다.

    통과면 0, 넘었으면 다시 쓸 수 있을 때까지 남은 초. FITHOME_DAILY_<이름>으로 상한을 바꾼다(0이면 그 호출을 끈다).
    서버가 재시작되면 0부터 다시 센다."""
    try:
        limit = int(os.environ.get(f"FITHOME_DAILY_{name.upper()}") or default)
    except ValueError:
        limit = default
    wait = float(DAY) if limit <= 0 else _budgets.take((name,), limit, DAY)
    if wait:
        log_event("daily_budget_exhausted", budget=name)
    return wait


def allow_agent_call(handler) -> bool:
    """AI 상담 전체 하루 상한. 호출마다 과금되므로 넘으면 429로 알리고 화면이 기본 답변으로 넘어간다."""
    wait = within_daily_budget("agent", AGENT_DAILY_LIMIT)
    if wait:
        reject(handler, HTTPStatus.TOO_MANY_REQUESTS, "오늘 AI 상담 한도 소진 · 기본 답변으로 안내", wait)
        return False
    return True


def _host_allowed(handler) -> bool:
    """DNS 리바인딩 방어: 이 PC에서만 여는 서버(루프백 바인딩)는 localhost 이름으로 온 요청만 받는다.

    운영자가 같은 서버의 프록시 뒤라고 밝힌 경우(FITHOME_TRUST_PROXY=1)에는 프록시가 공개 도메인을 Host로 넘기므로 검사하지 않는다."""
    try:
        if behind_proxy() or not ip_address(handler.server.server_address[0]).is_loopback:
            return True
    except ValueError:
        return True
    try:
        host = urlsplit("//" + (handler.headers.get("Host") or "")).hostname
    except ValueError:
        return False
    return host in {"localhost", "127.0.0.1", "::1"}


def admit(handler) -> bool:
    """요청을 처리해도 되면 True. 아니면 응답을 보내고 False.

    요청 줄과 헤더를 읽은 직후에 메서드와 상관없이 한 번 부른다. 거절하는 요청(지원하지 않는 메서드, 잘못된 Host)도 요청 수에 넣는다."""
    if not allow(handler, "general"):
        return False
    if not _host_allowed(handler):
        log_event("host_rejected", handler)
        reject(handler, HTTPStatus.MISDIRECTED_REQUEST, "허용되지 않은 주소로 온 요청")
        return False
    try:
        path = urlsplit(handler.path).path
    except ValueError:  # 'GET //[' 처럼 해석할 수 없는 주소
        reject(handler, HTTPStatus.BAD_REQUEST, "요청 주소 형식 오류")
        return False
    name = {"POST": _POST_LIMIT, "GET": _GET_LIMIT}.get(handler.command, {}).get(path)
    return name is None or allow(handler, name)


class Busy(Exception):
    """동시 업로드 자리가 없다."""


_upload_lock = threading.Lock()
_uploads: dict[str, int] = {}


@contextmanager
def upload_slot(handler):
    """업로드 본문을 읽고 판독하는 동안 자리를 잡는다. 전체·접속자별 자리가 없으면 Busy."""
    client = client_id(handler)
    with _upload_lock:
        if sum(_uploads.values()) >= UPLOAD_SLOTS or _uploads.get(client, 0) >= UPLOAD_SLOTS_PER_CLIENT:
            raise Busy
        _uploads[client] = _uploads.get(client, 0) + 1
    try:
        yield
    finally:
        with _upload_lock:
            _uploads[client] -= 1
            if not _uploads[client]:
                del _uploads[client]


class _DeadlineReader(io.RawIOBase):
    """정해진 시각까지만 읽는 소켓 리더. 한 바이트씩 흘려 보내며 연결을 붙잡지 못하게 한다."""

    def __init__(self, sock, seconds: float):
        self._sock = sock
        self.deadline = time.monotonic() + seconds

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request deadline")
        self._sock.settimeout(min(IDLE_TIMEOUT_SECONDS, remaining))
        try:
            return self._sock.recv_into(buffer)
        finally:
            self._sock.settimeout(IDLE_TIMEOUT_SECONDS)  # 응답을 보낼 때는 원래 제한 시간으로


def request_reader(sock):
    """요청 줄·헤더를 HEADER_SECONDS 안에 받는 리더. 본문은 read_body가 크기에 맞춰 기한을 다시 잡는다."""
    return io.BufferedReader(_DeadlineReader(sock, HEADER_SECONDS))


def read_body(handler, max_bytes: int) -> bytes:
    """Content-Length만큼 본문을 읽는다. 크기가 어긋나거나 최소 전송 속도에 못 미치면 ValueError."""
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = -1
    if length <= 0 or length > max_bytes:
        raise PublicError("요청 본문 크기 오류")
    handler.body_taken = True
    deadline = time.monotonic() + IDLE_TIMEOUT_SECONDS + length / MIN_BODY_BYTES_PER_SECOND
    raw = getattr(handler.rfile, "raw", None)
    if isinstance(raw, _DeadlineReader):
        raw.deadline = deadline
    chunks, remaining = [], length
    try:
        while remaining:
            chunk = handler.rfile.read1(min(remaining, 65536))
            if not chunk or time.monotonic() > deadline:
                raise PublicError("요청 본문 수신 실패 · 다시 시도")
            chunks.append(chunk)
            remaining -= len(chunk)
    except TimeoutError:
        raise PublicError("요청 본문 수신 실패 · 다시 시도") from None
    return b"".join(chunks)


def discard_unread_body(handler) -> None:
    """본문을 읽기 전에 응답한 요청(한도 초과·출처 불일치·크기 초과)의 남은 본문을 잠깐 읽어 버린다.

    안 읽고 닫으면 운영체제가 연결을 초기화해서, 접속자나 앞단 프록시가 응답 대신 연결 오류를 본다."""
    headers = getattr(handler, "headers", None)
    raw = getattr(getattr(handler, "rfile", None), "raw", None)
    if headers is None or getattr(handler, "body_taken", False) or not isinstance(raw, _DeadlineReader):
        return
    try:
        remaining = min(int(headers.get("Content-Length") or 0), DISCARD_BYTES)
        raw.deadline = time.monotonic() + DISCARD_SECONDS
        while remaining > 0:
            chunk = handler.rfile.read1(min(remaining, 65536))
            if not chunk:
                return
            remaining -= len(chunk)
    except (OSError, ValueError):
        pass


def security_headers(handler) -> list[tuple[str, str]]:
    """모든 응답에 붙이는 보안 헤더. 요청을 다 읽기 전에 내는 오류 응답에도 붙는다."""
    path = unquote(request_path(handler))
    landlord = path.rsplit("/", 1)[-1].casefold() == "landlord.html"
    received = getattr(handler, "headers", None)
    headers = [
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        # 지도 타일 서버가 출처 확인에 Referer를 쓰므로 기본 화면은 출처(origin)까지만 보낸다.
        ("Referrer-Policy", "no-referrer" if landlord else "strict-origin-when-cross-origin"),
        ("Content-Security-Policy", API_CSP if path.startswith("/api/") else LANDLORD_CSP if landlord else APP_CSP),
        ("Cross-Origin-Opener-Policy", "same-origin-allow-popups"),
        ("Cross-Origin-Resource-Policy", "same-origin"),
        ("Permissions-Policy", "camera=(), geolocation=(), payment=(), usb=()"),
    ]
    if received is not None and behind_proxy():
        # 프록시가 여러 개면 값이 쉼표로 이어진다. 우리 바로 앞의 프록시가 붙인 마지막 값을 본다.
        scheme = received.get("X-AppService-Proto") or received.get("X-Forwarded-Proto") or ""
        if scheme.rsplit(",", 1)[-1].strip().lower() == "https":
            headers.append(("Strict-Transport-Security", "max-age=63072000; includeSubDomains"))
    return headers


_BUSY_RESPONSE = ("HTTP/1.0 503 Service Unavailable\r\nRetry-After: 5\r\nContent-Length: 0\r\nConnection: close\r\n"
                  "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\n"
                  f"Content-Security-Policy: {API_CSP}\r\n\r\n").encode("ascii")


class GuardedServer(ThreadingHTTPServer):
    """동시 연결 수를 묶는다. 자리가 없으면 스레드를 더 만들지 않고 바로 503으로 답한다."""

    request_queue_size = 128  # 한꺼번에 몰린 접속은 운영체제 대기열에 세운다(기본값 5)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._peer_lock = threading.Lock()
        self._peers: dict[str, int] = {}
        self._refused: deque = deque()  # (닫을 시각, 소켓). 접속을 받는 스레드만 만진다

    @staticmethod
    def _peer(client_address) -> str:
        """주소별 연결 수를 셀 키. 프록시 뒤(모든 연결이 프록시 주소로 온다)와 이 PC 안의 접속은 세지 않는다."""
        if behind_proxy():
            return ""
        try:
            return "" if ip_address(client_address[0]).is_loopback else _network_key(client_address[0])
        except ValueError:
            return ""

    def _enter(self, peer: str) -> bool:
        if peer:
            with self._peer_lock:
                if self._peers.get(peer, 0) >= MAX_CONNECTIONS_PER_PEER:
                    return False
                self._peers[peer] = self._peers.get(peer, 0) + 1
        # 접속을 받는 스레드는 자리를 기다리지 않는다. 기다리면 자리가 찬 동안 새 접속이 모두 한 줄로 밀린다.
        if self._slots.acquire(blocking=False):
            return True
        self._leave_peer(peer)
        return False

    def _leave_peer(self, peer: str) -> None:
        if peer:
            with self._peer_lock:
                self._peers[peer] -= 1
                if not self._peers[peer]:
                    del self._peers[peer]

    def process_request(self, request, client_address):
        peer = self._peer(client_address)
        if self._enter(peer):
            try:
                super().process_request(request, client_address)
            except BaseException:
                self._slots.release()  # 스레드를 만들지 못했으면 자리를 돌려준다
                self._leave_peer(peer)
                raise
            return
        log_event("connection_refused", peer=peer or "all")
        try:
            request.setblocking(False)  # 여기서도 기다리지 않는다
            request.send(_BUSY_RESPONSE)
            request.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        self._refused.append((time.monotonic() + REFUSED_LINGER_SECONDS, request))
        while len(self._refused) > MAX_REFUSED_LINGERING:
            self._close_refused()

    def _close_refused(self) -> None:
        request = self._refused.popleft()[1]
        try:
            request.recv(65536)  # 그사이 도착한 요청을 읽고 닫는다(안 읽고 닫으면 접속자에게 연결 초기화로 보인다)
        except OSError:
            pass
        self.shutdown_request(request)

    def service_actions(self) -> None:
        # serve_forever가 접속을 하나 받을 때마다, 접속이 없어도 0.5초마다 부른다.
        super().service_actions()
        now = time.monotonic()
        while self._refused and self._refused[0][0] <= now:
            self._close_refused()

    def server_close(self) -> None:
        super().server_close()
        while self._refused:
            self._close_refused()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()
            self._leave_peer(self._peer(client_address))

    def handle_error(self, request, client_address):
        # 접속자가 끊은 연결은 기록하지 않는다. 그 밖의 오류는 전체 스택 대신 종류와 위치만 한 줄로 남긴다.
        exc = sys.exc_info()[1]
        if exc is not None and not isinstance(exc, (ConnectionError, TimeoutError)):
            log_failure(None, exc, "handler_crash")
