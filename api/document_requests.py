"""집주인 서류 제출과 임차인의 원문 근거 확인. PDF 원본은 저장하지 않는다."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import accumulate
from pathlib import Path


MAX_PDF_BYTES = 4 * 1024 * 1024
MAX_LINE_CHARS = 1000
REQUEST_LIFETIME = 7 * 86400
MAX_REQUESTS = 1000
PDF_SLOTS = threading.BoundedSemaphore(2)
KINDS = {
    "fixedDate": ("확정일자부여현황", "확정일자부여정보", "선순위임차보증금확인서", "타전세계약체결내역확인서"),
    "moveIn": ("전입세대확인서", "전입세대열람내역"),
    "nationalTax": ("납세증명서", "국세납세증명서"),
    "localTax": ("지방세납세증명",),
}
_STATEMENT_TITLES = {"선순위임차보증금확인서", "타전세계약체결내역확인서"}
_ADDRESS_FIELD = re.compile(r"^\s*(?:소\s*재\s*지(?:\s*주소)?|(?:주택|부동산|건물|물건|대상)\s*(?:의\s*)?"
                            r"(?:소\s*재\s*지|주\s*소)|도로명\s*주소|주\s*소)\s*[:：]?\s*(.*)$")
_PARTIAL = re.compile(r"(?:일부(?:세대|호실|임차|보증금)|(?:세대|호실|보증금)(?:일부|미포함|제외)|"
                      r"(?:부분합계|확인된(?:세대|호실)만|(?:세대|호실)누락))")
_ISSUE_LABEL = r"(?:발급(?:일자|일시|일)|발행(?:일자|일시|일)|교부(?:일자|일시|일)|작성(?:일자|일))"
_EXPIRY_LABEL = r"(?:유효기간(?:의?만료일)?|유효기한|만료일)"
_TOTAL_LABEL = r"(?:선순위(?:임차|임대차)?보증금(?:의)?(?:총액|총계|합계(?:금액)?))"
_BUILDING_SCOPE = r"(?:(?:해당)?(?:건물|주택|다가구)전체|전체(?:건물|주택|세대|호실))"
_SCOPED_TOTAL_LABEL = rf"(?:[\(\[]?{_BUILDING_SCOPE}[)\]]?)?{_TOTAL_LABEL}(?:[\(\[]?{_BUILDING_SCOPE}[)\]]?)?"
_MONEY = re.compile(r"^(?:금)?(?:(\d+(?:\.\d+)?)억)?(?:(\d+(?:\.\d+)?)(천만|백만|십만|만|천)?)?원(?:정)?$")
_DATE = re.compile(r"(?<!\d)((?:19|20)\d\d)\s*(?:[-./]|년)\s*(\d{1,2})\s*(?:[-./]|월)\s*(\d{1,2})(?!\d)")
_UNITS = {"": 1, "천": 1000, "만": 10000, "십만": 100000, "백만": 1000000, "천만": 10000000}
_KST = timezone(timedelta(hours=9))
# 동의 문안을 바꾸면 버전도 바꾼다. 이전 문안에 동의한 화면의 제출은 서버가 받지 않는다.
CONSENT_VERSION = "2026-11-28"
CONSENT_TERMS = (
    {"title": "이용 목적",
     "text": "제출한 서류에서 주소·발급일·유효기한·선순위 보증금 총액 등 계약 전 점검에 필요한 내용을 읽어, "
             "이 링크를 보낸 임차인의 전세 위험 점검에만 사용합니다."},
    {"title": "임차인에게 보이는 범위",
     "text": "서류 종류, 주소 일치 여부, 발급일·유효기한, 읽은 금액, 판독 근거가 된 원문 줄(주민등록번호 형식은 가림), "
             "동의 시각과 문안 버전이 보입니다. 제출자 신원은 확인하지 않으므로 '링크로 제출된 서류'로 표시됩니다."},
    {"title": "보관 기간",
     "text": "읽은 내용과 원문 줄은 서류 요청의 만료일까지만 보관하고, 요청이 만료되면 함께 삭제합니다."},
    {"title": "원본 PDF",
     "text": "원본 PDF 파일은 저장하지 않습니다. 내용을 읽은 뒤 같은 파일인지 확인하는 지문(해시)만 남깁니다."},
)


class DocumentRequestError(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _today():
    return datetime.now(_KST).date()


def _norm(value):
    return unicodedata.normalize("NFKC", value)


def _compact(text):
    return "".join(_norm(text).split())


def _address_key(value):
    # A space between numbers separates building and unit identifiers.
    normalized = re.sub(r"(?<=\d)\s+(?=\d)", "|", _norm(value))
    normalized = re.sub(r"^(서울|부산|대구|인천|광주|대전|울산|세종)(?:특별자치시|특별시|광역시|시)?(?=\s)", r"\1 ", normalized)
    return "".join(normalized.split())


def _requested_building(address):
    """Drop only the requested room number; retain the entire lot, building and 동."""
    raw = _norm(address).strip()
    room = re.search(r"(?:[\s,]+|(?<=동))제?\s*[Bb]?\d+(?:-\d+)?\s*호(?:실)?$", raw)
    if not room:
        return None
    base = raw[:room.start()].strip()
    if not re.search(r"(?:로|길|동|리|가)\s+(?:산\s*)?\d+", base):
        return None
    return _address_key(base)


def _fingerprint(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _invalid_token():
    return DocumentRequestError(404, "서류 요청 없음 또는 유효기간 경과")


def _store_root():
    root = Path(os.environ.get("FITHOME_DOCUMENT_STORE") or Path.home() / ".fithome" / "document-requests").expanduser().resolve()
    repo = Path(__file__).resolve().parents[1]
    if root == repo or repo in root.parents:
        raise DocumentRequestError(503, "서류 저장 경로는 서비스 공개 폴더 밖으로 설정 필요")
    return root


def private_db_file(name):
    """A 0600 SQLite file under the document store, which must stay outside the served repository."""
    root = _store_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    dbfile = root / name
    with os.fdopen(os.open(dbfile, os.O_RDWR | os.O_CREAT, 0o600), "rb"):
        pass
    return dbfile


@contextmanager
def _db():
    dbfile = private_db_file("requests.sqlite3")
    conn = sqlite3.connect(dbfile, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA secure_delete=ON")  # 만료·삭제된 서류 내용이 DB 파일의 빈 공간에 남지 않게 0으로 덮는다
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY, owner TEXT NOT NULL UNIQUE, recipient TEXT NOT NULL UNIQUE,
                address TEXT NOT NULL, requested TEXT NOT NULL, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS documents (
                request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
                kind TEXT NOT NULL, fingerprint TEXT NOT NULL, detail TEXT NOT NULL,
                PRIMARY KEY(request_id, kind)
            );
        """)
        yield conn
    finally:
        conn.close()


def purge_expired():
    """일반 조회에는 쓰기 작업을 섞지 않는다. 서버가 별도로 실행한다."""
    if (_store_root() / "requests.sqlite3").is_file():
        with _db() as conn, conn:
            conn.execute("DELETE FROM requests WHERE expires <= ?", (int(time.time()),))


def _token(payload, role):
    secret = payload.get(role + "Token")
    if not isinstance(secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", secret):
        raise _invalid_token()
    return secret


def _request(conn, payload, role):
    secret = _token(payload, role)
    column = {"owner": "owner", "recipient": "recipient"}[role]
    row = conn.execute(f"SELECT * FROM requests WHERE {column}=? AND expires>?",
                       (_fingerprint(secret), int(time.time()))).fetchone()
    if row is None:
        raise _invalid_token()
    return row


@contextmanager
def _authorized(payload, role, *, write=False):
    _token(payload, role)  # 형식 오류는 파일을 열기 전에 거절한다.
    if not (_store_root() / "requests.sqlite3").is_file():
        raise _invalid_token()
    with _db() as conn, conn:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        row = _request(conn, payload, role)
        yield conn, row


def _public(row):
    return {"ok": True, "address": row["address"], "requested": json.loads(row["requested"]),
            "expiresAt": datetime.fromtimestamp(row["expires"], timezone.utc).isoformat()}


def _validate_requested(kinds):
    if (not isinstance(kinds, list) or not kinds or len(kinds) > len(KINDS) or
            any(not isinstance(k, str) or k not in KINDS for k in kinds) or len(set(kinds)) != len(kinds)):
        raise DocumentRequestError(400, "요청 서류 종류 확인 필요")


def create_request(payload):
    address = payload.get("address")
    kinds = payload.get("requested", list(KINDS))
    if not isinstance(address, str) or not 4 <= len(address.strip()) <= 220 or any(ord(c) < 32 for c in address):
        raise DocumentRequestError(400, "요청 대상 주택 전체 주소 입력 필요")
    _validate_requested(kinds)
    owner, recipient = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with _db() as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM requests WHERE expires <= ?", (int(time.time()),))
        if conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] >= MAX_REQUESTS:
            raise DocumentRequestError(429, "서류 요청 추가 불가 · 잠시 후 재시도")
        conn.execute("INSERT INTO requests(owner,recipient,address,requested,expires) VALUES(?,?,?,?,?)",
                     (_fingerprint(owner), _fingerprint(recipient), address.strip(), json.dumps(kinds),
                      int(time.time()) + REQUEST_LIFETIME))
        row = _request(conn, {"ownerToken": owner}, "owner")
        return {**_public(row), "ownerToken": owner, "recipientToken": recipient}


def _current_evidence(doc):
    """Recheck documented expiry and FitHome's freshness rule even for accepted evidence."""
    from jeonse_verdict import REGISTRY_FRESH_DAYS

    today = _today()
    issues = []
    if doc.get("expiresOn") and doc["expiresOn"] < today.isoformat():
        issues.append("문서 표시 유효기한 경과")
    if doc["kind"] == "fixedDate" and doc.get("issuedAt"):
        age = (today - date.fromisoformat(doc["issuedAt"])).days
        if age > REGISTRY_FRESH_DAYS:
            issues.append(f"핏홈은 선순위 변동 반영을 위해 최근 {REGISTRY_FRESH_DAYS}일 이내 발급·작성 자료만 사용 · 새 서류 요청 필요")
        elif age < 0:
            issues.append("발급일이 미래 날짜")
    if doc["kind"] in {"nationalTax", "localTax"} and doc.get("issuedAt") and not doc.get("expiresOn"):
        # 납세증명서는 문서에 미래 유효기한이 있으면 그 기한이 우선하고, 없으면 발급일이 최근 기간 이내여야 한다.
        age = (today - date.fromisoformat(doc["issuedAt"])).days
        if age > REGISTRY_FRESH_DAYS:
            issues.append(f"유효기한 없는 납세증명서는 최근 {REGISTRY_FRESH_DAYS}일 이내 발급분만 사용 · 새 증명서 요청 필요")
    if issues:
        doc["status"] = "needs_review"
        doc["amount10k"] = None
        doc["issues"].extend(issue for issue in issues if issue not in doc["issues"])
    return doc


def _owner_view(conn, row):
    docs = [_current_evidence(json.loads(item[0])) for item in conn.execute(
        "SELECT detail FROM documents WHERE request_id=? ORDER BY kind", (row["id"],))]
    prior = None
    for doc in docs:
        # 이전 버전이 저장한 근거도 응답 직전에 원문 순서로 한 번 더 확인한다.
        rows = sorted(doc.get("evidence", []), key=lambda item: (item["page"], item["line"]))
        for item, masked in zip(rows, redact_lines([item["text"] for item in rows])):
            item["text"] = masked
        if doc["kind"] == "fixedDate" and doc["status"] == "confirmed":
            prior = doc["amount10k"]
    return {**_public(row), "documents": docs, "priorDeposits10k": prior}


def get_request(payload):
    with _authorized(payload, "owner") as (conn, row):
        return _owner_view(conn, row)


def extend_request(payload):
    additions = payload.get("requested")
    _validate_requested(additions)
    with _authorized(payload, "owner", write=True) as (conn, row):
        merged = list(dict.fromkeys([*json.loads(row["requested"]), *additions]))
        conn.execute("UPDATE requests SET requested=? WHERE id=?", (json.dumps(merged), row["id"]))
        return _owner_view(conn, _request(conn, payload, "owner"))


def confirmed_prior(owner_token, address):
    if not isinstance(address, str) or not owner_token:
        return None
    try:
        with _authorized({"ownerToken": owner_token}, "owner") as (conn, row):
            if _address_key(row["address"]) == _address_key(address):
                return _owner_view(conn, row)["priorDeposits10k"]
    except DocumentRequestError as exc:
        if exc.status != 404:
            raise
    return None


def get_recipient(payload):
    with _authorized(payload, "recipient") as (conn, row):
        submitted = [r[0] for r in conn.execute("SELECT kind FROM documents WHERE request_id=?", (row["id"],))]
        return {**_public(row), "submitted": submitted,
                "consent": {"version": CONSENT_VERSION, "terms": [dict(t) for t in CONSENT_TERMS]}}


def _consent(payload):
    """화면 체크박스와 별도로, 현재 문안 버전에 대한 동의가 요청에 담겼는지 서버가 확인한다."""
    consent = payload.get("consent")
    if not isinstance(consent, dict) or consent.get("agreed") is not True:
        raise DocumentRequestError(400, "서류 제출 동의 필요 · 동의 내용 확인 후 동의")
    if consent.get("version") != CONSENT_VERSION:
        raise DocumentRequestError(400, "동의 문안 변경됨 · 페이지 새로 고침 후 변경 내용 확인, 재동의 필요")
    return {"consentVersion": CONSENT_VERSION,
            "consentAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _worker_env():
    """PDF 판독 프로세스에 넘기는 환경 변수. API 키 같은 서버 비밀은 빼고 실행에 필요한 값만 남긴다."""
    return {name: os.environ[name] for name in ("PATH", "LD_LIBRARY_PATH", "LANG", "LC_ALL") if name in os.environ}


def _pdf_lines(raw):
    """Run the installed text extractor in a short-lived process. No document is written to disk."""
    # 판독 한 건은 길어야 10초다. 자리가 날 때까지 그만큼은 기다려, 몇 건이 겹쳤다고 바로 거절하지 않는다.
    if not PDF_SLOTS.acquire(timeout=10):
        raise DocumentRequestError(429, "다른 서류 판독 중 · 잠시 후 재제출")
    try:
        process = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--pdf-lines"],
                                 input=raw, capture_output=True, timeout=10, env=_worker_env())
    except subprocess.TimeoutExpired:
        raise DocumentRequestError(422, "제한 시간 내 판독 실패 · 해당 서류만 담은 PDF로 제출 필요") from None
    finally:
        PDF_SLOTS.release()
    if process.returncode == 3:
        raise DocumentRequestError(503, "서버 PDF 판독 모듈 사용 불가")
    if process.returncode != 0:
        raise DocumentRequestError(422, "PDF 판독 실패 · 잠금 없는 25쪽 이하 원본 PDF 제출 필요")
    pages = json.loads(process.stdout)
    # 뽑은 줄은 이 서버 프로세스 안에서 정규식으로 해석한다(판독 프로세스의 CPU 제한 밖이다).
    # 추출기가 여러 칸을 한 줄로 합친 경우도 있어, 지나치게 긴 줄은 문서 전체를 거절한다.
    if any(len(line) > MAX_LINE_CHARS for page in pages for line in page):
        raise DocumentRequestError(422, "한 줄이 지나치게 긴 PDF · 발급받은 원본 PDF 제출 필요")
    return pages


def _extract_worker():
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # 판독 프로세스는 파일을 쓰지 못한다(결과는 표준 출력으로만 낸다)
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
    try:
        import pymupdf
    except ImportError:
        pymupdf = None
    try:
        raw = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
        if len(raw) > MAX_PDF_BYTES:
            return 2
        if pymupdf is not None:
            document = pymupdf.open(stream=raw, filetype="pdf")
            if document.needs_pass or not 1 <= len(document) <= 25:
                return 2
            texts = (page.get_text() for page in document)
        else:
            from io import BytesIO
            import pypdf
            import pypdf.filters as filters
            if hasattr(filters, "ZLIB_MAX_OUTPUT_LENGTH"):
                filters.ZLIB_MAX_OUTPUT_LENGTH = 8 * 1024 * 1024
            document = pypdf.PdfReader(BytesIO(raw), strict=False)
            if document.is_encrypted or not 1 <= len(document.pages) <= 25:
                return 2
            texts = (page.extract_text() or "" for page in document.pages)
        pages, count = [], 0
        for content in texts:
            count += len(content)
            if count > 125000:
                return 2
            pages.append(content.splitlines())
        print(json.dumps(pages, ensure_ascii=False))
    except ImportError:
        return 3
    except Exception:
        return 2
    return 0


def _date_in(text):
    hits = _DATE.findall(_norm(text))
    if len(hits) != 1:
        return None
    try:
        return date(*map(int, hits[0])).isoformat()
    except ValueError:
        return None


def _amount_in(value):
    if "," in value and any(not re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})+", group)
                            for group in re.findall(r"[0-9,]*,[0-9,]*", value)):
        return None
    raw = value.replace(",", "")
    m = _MONEY.fullmatch(raw)
    if not m or not (m[1] or m[2]):
        return None
    won = Decimal(m[1] or "0") * 100000000 + Decimal(m[2] or "0") * _UNITS[m[3] or ""]
    if won > 10000000000000 or won != int(won):
        return None
    return int(won) / 10000


def _field(line, label):
    matched = re.fullmatch(label + r"\s*[:：]?\s*(.*)", _compact(line))
    return matched[1] if matched else None


# 원문 줄에 남기지 않는 값: 주민등록번호(구분 기호가 없거나 다르거나 뒷자리가 가려진 것 포함), 전화번호, 이메일.
# 모양만 다른 글자(전각 숫자·기호, 가운뎃점, 여러 가지 줄표, 폭 없는 공백)는 글자 수가 같은 대조용 사본에서
# 흔한 글자로 바꿔 놓고 찾은 뒤, 원문의 같은 자리를 가린다.
_LOOKALIKE = str.maketrans(
    "".join(map(chr, range(0xFF10, 0xFF1A))) + "\uff0b\uff20\uff0e\uff0a" + "\u00b7\u30fb\u318d"
    + "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\uff0d\ufe63\u2500\u3161\u30fc" + "\u200b\u200c\u200d\u2060\ufeff",
    "0123456789" + "+@.*" + "..." + "-" * 12 + " " * 5)
_LOOKALIKE.update(str.maketrans("（）。｡／", "()../"))
_SEP = r"[\s\-./()]"
_PHONE = rf"(?:(?:1[016-9]|70){_SEP}*\d{{3,4}}{_SEP}*\d{{4}}|\d{{1,2}}{_SEP}+\d{{3,4}}{_SEP}+\d{{4}})"
_RRN_TAIL = r"[1-8*](?:\s*[\d*]){6}"
# 앞뒤에 다른 숫자가 바로 붙어 있으면 다른 번호(문서번호·금액)로 보고 넘어간다. '+82'로 시작하면 앞의 숫자와 섞일 일이 없어 그대로 찾는다.
_PRIVATE_NUMBER = re.compile(
    rf"(?:(?<!\d)(?:\d{{6}}{_SEP}*{_RRN_TAIL}"  # 주민등록번호·외국인등록번호
    rf"|0{_PHONE})|\+82{_SEP}*{_PHONE})(?!\d)")
# 줄표나 빗금이 있는 주민등록번호는 앞뒤에 다른 숫자가 이어져도 가린다.
_GLUED_RRN = re.compile(rf"\d{{6}}\s*[-/]\s*{_RRN_TAIL}")
_EMAIL_LOCAL = "._!#$%&'*+/=?^_`{|}~-"


def _email_spans(text, breaks):
    """이메일 자리를 '@' 양옆만 보고 찾는다. 줄이 아무리 길어도 글자 수에 비례하는 시간만 쓴다.

    정규식 하나로 찾으면 '@' 없는 긴 글자열에서 글자 수의 제곱만큼 느려져, 업로드 한 건이 서버를 수십 초 멈춘다."""
    spans, at = [], text.find("@")
    while at != -1:
        start = at
        if at and text[at - 1] == '"':
            for opening in range(at - 2, max(-1, at - 65), -1):
                if text[opening] == '"' and (not opening or text[opening - 1] != "\\"):
                    start = opening
                    break
        else:
            while start > 0 and at - start < 64 and (text[start - 1].isalnum() or text[start - 1] in _EMAIL_LOCAL):
                if start in breaks and start < at:
                    # 별도 행의 한글 제목·주소 끝 숫자를 앞부분으로 오인하지 않는다.
                    prev = text[start - 1]
                    if text[start] != "." and not (prev.isascii() and (prev.isalpha() or prev in _EMAIL_LOCAL)):
                        break
                start -= 1
        end = at + 1
        dot = None
        while end < len(text) and end - at <= 255 and (text[end].isalnum() or text[end] in "._-"):
            # 한 줄에서 주소가 끝났으면 다음 줄의 제목·도로명까지 도메인에 포함하지 않는다.
            if end in breaks and dot is not None and end - dot >= 3 and text[end] != ".":
                break
            if text[end] == ".":
                dot = end
            end += 1
        labels, last = text[at + 1:end].split("."), ""
        # 최상위 도메인은 글자뿐이다. 칸이 붙어 뽑힌 뒤쪽 숫자("example.com010-1234-5678", "example.com.031.123.4567")는 주소에 넣지 않는다.
        while len(labels) > 1:
            last = labels[-1]
            if not last.startswith("xn--"):
                last = last[:next((i for i, ch in enumerate(last) if not ch.isalpha()), len(last))]
            if len(last) >= 2:
                break
            labels.pop()
        head = ".".join(labels[:-1])
        if start < at and head and len(last) >= 2:
            spans.append((start, at + 1 + len(head) + 1 + len(last)))
        at = text.find("@", end)
    return spans


def _private_spans(text, breaks=frozenset()):
    shadow = text.translate(_LOOKALIKE)
    if not shadow.isascii():
        shadow = "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in shadow)
    spans = [(start, end, "[이메일 가림]") for start, end in _email_spans(shadow, breaks)]
    numbers = [found.span() for found in _GLUED_RRN.finditer(shadow)]
    # 찾은 자리를 비워 두고 나머지를 찾는다. 그 번호에 붙어 있던 전화번호·주민등록번호도 이제 따로 떨어져 걸린다.
    shadow = _GLUED_RRN.sub(lambda found: " " * len(found[0]), shadow)
    numbers += [found.span() for found in _PRIVATE_NUMBER.finditer(shadow)]
    spans += [(start, end, "[개인번호 가림]") for start, end in numbers]
    return spans


def redact(text):
    return _mask_spans(text, _private_spans(text))


def _mask_spans(text, spans):
    parts, done = [], 0
    for start, end, label in sorted(spans):
        if start >= done:
            parts += [text[done:start], label]
        done = max(done, end)  # 겹친 구간(붙어 뽑힌 번호와 이메일)은 앞의 표지 하나로 끝까지 가린다
    return "".join(parts) + text[done:]


def redact_lines(lines):
    """PDF 줄바꿈을 제거한 사본에서 행을 걸치는 값도 찾고 원본 줄 번호는 유지한다."""
    if len(lines) < 2:
        return [redact(line) for line in lines]
    # 한 줄씩 찾은 구간도 따로 유지한다. 이어 붙일 때 앞뒤 숫자에 섞일 수 있다.
    trimmed = [line.strip() for line in lines]
    joined = "".join(trimmed)
    spans = sorted(_private_spans(joined, set(accumulate(map(len, trimmed)))))
    masked, offset, cursor = [], 0, 0
    for line, content in zip(lines, trimmed):
        end = offset + len(content)
        padding = len(line) - len(line.lstrip())
        while cursor < len(spans) and spans[cursor][1] <= offset:
            cursor += 1
        local = _private_spans(line)
        j = cursor
        while j < len(spans) and spans[j][0] < end:
            left, right, label = spans[j]
            if content and (left < offset or right > end):
                local.append((padding + max(left, offset) - offset, padding + min(right, end) - offset, label))
            j += 1
        masked.append(_mask_spans(line, local))
        offset = end
    return masked


def _safe_pages(pages):
    rows = iter(redact_lines([line for page in pages for line in page]))
    return [[next(rows) for _ in page] for page in pages]


def _evidence(field, page, line, text):
    # Retain source lines, not complete certificates or personal register numbers.
    return {"field": field, "page": page, "line": line, "text": redact(text.strip())[:350]}


def _analyze(kind, address, pages):
    safe = _safe_pages(pages)
    evidence, dates, expiries, addresses, amounts, issues = [], [], [], [], [], []
    titles = set()
    entries = []
    notes = []
    partial_total = False
    whole_building = False
    for page_index, lines in enumerate(pages, 1):
        for i, raw in enumerate(lines):
            if not raw.strip():
                continue
            line = _compact(raw)
            for title in KINDS[kind]:
                if title in line and len(line) <= 64 and not (kind == "nationalTax" and "지방세" in line):
                    if title not in titles:
                        evidence.append(_evidence("title", page_index, i + 1, safe[page_index - 1][i]))
                    titles.add(title)
            marker = _ADDRESS_FIELD.fullmatch(_norm(raw))
            if marker:
                value = marker[1]
                evidence.append(_evidence("address", page_index, i + 1, safe[page_index - 1][i]))
                if not value and i + 1 < len(lines):
                    value = lines[i + 1]
                    evidence.append(_evidence("address", page_index, i + 2, safe[page_index - 1][i + 1]))
                addresses.append(_address_key(value))
            for key, label, output in (("issuedAt", _ISSUE_LABEL, dates),
                                       ("expiresOn", _EXPIRY_LABEL, expiries)):
                value = _field(raw, label)
                if value is None:
                    continue
                evidence.append(_evidence(key, page_index, i + 1, safe[page_index - 1][i]))
                if not value and i + 1 < len(lines):
                    value = _compact(lines[i + 1])
                    evidence.append(_evidence(key, page_index, i + 2, safe[page_index - 1][i + 1]))
                output.append(_date_in(value))
            if kind == "fixedDate":
                if _PARTIAL.search(line):
                    partial_total = True
                    evidence.append(_evidence("entry", page_index, i + 1, safe[page_index - 1][i]))
                if re.fullmatch(rf"(?:대상범위|산정범위|확인범위|적용범위|범위)[:：]?{_BUILDING_SCOPE}", line):
                    whole_building = True
                    evidence.append(_evidence("scope", page_index, i + 1, safe[page_index - 1][i]))
                value = _field(raw, _SCOPED_TOTAL_LABEL)
                if value is not None:
                    if re.search(_BUILDING_SCOPE, line):
                        whole_building = True
                    evidence.append(_evidence("amount", page_index, i + 1, safe[page_index - 1][i]))
                    if not value and i + 1 < len(lines):
                        value = _compact(lines[i + 1])
                        evidence.append(_evidence("amount", page_index, i + 2, safe[page_index - 1][i + 1]))
                    amounts.append(_amount_in(value))
                elif len(entries) < 8 and (
                    # 숫자 뒤에 '원'이 있는 보증금 줄. 정규식 하나("\d.*원")로 보면 '원' 없는 긴 숫자 줄에서 제곱으로 느리다.
                    ("보증금" in line and (digit := re.search(r"\d", line)) and "원" in line[digit.end():])
                    or re.fullmatch(r"(?:금)?[\d,억천만백십.]+(?:원(?:정)?)", line)
                    or re.fullmatch(r"\d{1,3}(?:,\d{3}){2,}", line)
                ):
                    entries.append(_evidence("entry", page_index, i + 1, safe[page_index - 1][i]))
    evidence.extend(entries)
    if not titles:
        issues.append("문서 제목으로 요청 서류 종류 확인 불가")
    expected = _address_key(address)
    # Only an entire address value is accepted. Prefixes, another unit and multiple targets do not match.
    matched = bool(addresses) and all(a == expected for a in addresses)
    address_status = "matched" if matched else ("different" if addresses else "missing")
    building_key = _requested_building(address) if kind == "fixedDate" else None
    building_match = building_key and addresses and all(a == building_key for a in addresses)
    if not matched and building_match and whole_building:
        matched = True
        address_status = "whole_building"
        notes.append("호수 제외 건물 주소 일치 · 원문에 건물 전체가 산정 범위로 표시")
    if kind in {"nationalTax", "localTax"}:
        address_status = "taxpayer_address"
        notes.append("납세증명서 주소는 납세자 주소일 수 있음 · 임대인과 납세자 동일 여부 원본 확인 필요")
    elif not matched:
        issues.append("호수 누락 자료는 해당 건물 전체 선순위 보증금 합계임을 원문에 명시하고 동·건물번호 확인 필요"
                      if building_match else "요청 주소와 같은 소재지 원문 확인 필요")
    issued = dates[0] if dates and len(set(dates)) == 1 else None
    if not issued or issued > _today().isoformat():
        issues.append("발급일 없음, 복수 날짜 또는 미래 날짜")
    expires = expiries[0] if expiries and len(set(expiries)) == 1 else None
    if expiries and (not expires or expires < _today().isoformat() or (issued and expires < issued)):
        issues.append("문서 유효기한 확인 불가 또는 경과")
    amount = amounts[0] if len(amounts) == 1 else None
    if partial_total:
        issues.append("일부 세대·제외 금액 문구 존재 → 건물 전체 선순위 총액 반영 불가")
    if kind == "fixedDate" and amount is None:
        issues.append("선순위 보증금 총액 단일 행 확인 불가. 개별 계약 행은 합산 제외")
    if not any(any(line.strip() for line in page) for page in pages):
        issues.insert(0, "이미지 PDF 텍스트 판독 불가 · 텍스트 포함 원본 PDF 필요")
    document_type = kind
    if kind == "fixedDate":
        if titles.intersection(_STATEMENT_TITLES):
            document_type = "landlordStatement"
            notes.append("링크로 제출된 서류 · 임대인 작성 확인서 양식. 제출자 신원·선순위 금액은 공공기관 미확인")
        elif titles:
            document_type = "fixedDateRecord"
        if amount is None and entries:
            notes.append("금액 기재 원문 행. 각 행의 순위·현존 여부 별도 확인 필요")
    if len(evidence) > 45:
        issues.append("복수 기록 혼재 · 해당 물건 서류만 별도 제출 필요")
    if issues:
        amount = None
    return _current_evidence({"kind": kind, "documentType": document_type, "notes": notes,
            "status": "needs_review" if issues else "ready", "addressMatched": matched, "addressStatus": address_status,
            "issuedAt": issued, "expiresOn": expires, "amount10k": amount, "issues": issues,
            "evidence": evidence[:45]})


def submit_document(payload):
    kind = payload.get("kind")
    with _authorized(payload, "recipient") as (conn, row):
        if kind not in json.loads(row["requested"]):
            raise DocumentRequestError(400, "이 요청에 포함된 서류 선택 필요")
    consent = _consent(payload)
    data = payload.get("fileBase64")
    if not isinstance(data, str) or len(data) > ((MAX_PDF_BYTES + 2) // 3) * 4:
        raise DocumentRequestError(413, "서류당 4MB 이하 PDF 제출 필요")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error):
        raise DocumentRequestError(400, "파일 형식 오류") from None
    if len(raw) > MAX_PDF_BYTES or not raw.startswith(b"%PDF-"):
        raise DocumentRequestError(400, "4MB 이하 PDF 파일 제출 필요")
    fingerprint = hashlib.sha256(raw).hexdigest()
    with _authorized(payload, "recipient") as (conn, row):
        cached = conn.execute("SELECT detail FROM documents WHERE request_id=? AND kind=? AND fingerprint=?",
                              (row["id"], kind, fingerprint)).fetchone()
        if cached:
            return {"ok": True, "kind": kind, "status": _current_evidence(json.loads(cached[0]))["status"]}
    detail = _analyze(kind, row["address"], _pdf_lines(raw))
    detail["fingerprint"] = fingerprint
    # 같은 파일을 다시 보내면 처음 동의한 기록이 그대로 남는다.
    detail.update(consent)
    with _authorized(payload, "recipient", write=True) as (conn, row):
        # Retries of identical documents preserve an owner's confirmation.
        conn.execute("""INSERT INTO documents(request_id,kind,fingerprint,detail) VALUES(?,?,?,?)
                        ON CONFLICT(request_id,kind) DO UPDATE SET fingerprint=excluded.fingerprint,detail=excluded.detail
                        WHERE documents.fingerprint != excluded.fingerprint""",
                     (row["id"], kind, fingerprint, json.dumps(detail, ensure_ascii=False)))
        current = conn.execute("SELECT detail FROM documents WHERE request_id=? AND kind=?", (row["id"], kind)).fetchone()
        return {"ok": True, "kind": kind, "status": _current_evidence(json.loads(current[0]))["status"]}


def review_request(payload):
    with _authorized(payload, "owner", write=True) as (conn, row):
        kind, fingerprint = payload.get("kind"), payload.get("fingerprint")
        if not isinstance(kind, str) or kind not in KINDS or not isinstance(fingerprint, str):
            raise DocumentRequestError(400, "확인 대상 문서 지정 필요")
        doc = next((d for d in _owner_view(conn, row)["documents"] if d["kind"] == kind), None)
        if not doc or doc["fingerprint"] != fingerprint:
            raise DocumentRequestError(409, "서류 변경됨 · 최신 자료 재확인 필요")
        if doc["status"] not in {"ready", "confirmed"}:
            raise DocumentRequestError(422, "주소·발급일·필요 원문 대조 가능한 서류 필요")
        doc["status"] = "confirmed"
        conn.execute("UPDATE documents SET detail=? WHERE request_id=? AND kind=?",
                     (json.dumps(doc, ensure_ascii=False), row["id"], kind))
        return _owner_view(conn, row)


def confirmed_tax(owner_token, address):
    """같은 주소 요청에서 국세·지방세 납세증명서를 모두 원문 확인했으면 True."""
    if not isinstance(address, str) or not owner_token:
        return False
    try:
        with _authorized({"ownerToken": owner_token}, "owner") as (conn, row):
            if _address_key(row["address"]) == _address_key(address):
                confirmed = {doc["kind"] for doc in _owner_view(conn, row)["documents"] if doc["status"] == "confirmed"}
                return {"nationalTax", "localTax"} <= confirmed
    except DocumentRequestError as exc:
        if exc.status != 404:
            raise
    return False


if __name__ == "__main__" and sys.argv[1:] == ["--pdf-lines"]:
    raise SystemExit(_extract_worker())
