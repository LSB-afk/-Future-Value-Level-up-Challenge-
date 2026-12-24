"""전세 안심 판정 엔진.

입력(집 정보, 등기부 값, 임대인 정보, 확인 요청 상태)을 받아 등급과 근거를 돌려준다.
확인한 사실, 미확인 사항, 근거 수준과 대조할 서류를 항목별로 돌려준다.
위험 신호가 있으면 위험, 주의 신호나 필수 근거 공백이 있으면 주의, 그밖에는 안심이다.
사용자 진행률과 미검증 제보는 등급에 반영하지 않는다.

개별 등기라도 선순위 금액 공란은 0으로 보지 않는다. 다가구는 제출 서류에서 확인한 합계만 쓴다.
보증금과 선순위채권을 합한 비율은 은행 대출 LTV가 아니다. 핏홈 내부 경계는 다음과 같다.
- 70% 이상 주의, 80%는 집값 하락 여력을 읽기 위한 참고선, 90% 초과 위험.
- HUG는 자체 인정 주택가격과 별도 가입 요건을 적용한다. 핏홈 등급은 가입 판정이 아니다.
- 공시가격 × 140%: HUG가 공시가격 환산액을 먼저 쓰는 주택(연립·다세대·다가구 등)의 주택가격 산정 방식.
  이때 (보증금 + 선순위채권) 상한이 공시가격의 126%가 된다. 아파트·오피스텔은 시세가 먼저다.
"""

from __future__ import annotations

from datetime import date, datetime
from math import isfinite

from jeonse_guide import (
    DEPOSIT_MISSING_LABEL, MORTGAGE_PENDING_LABEL, PRIOR_PENDING_LABEL, aftercare, deposit_guide,
    documents, guarantees, market_gap_check, pending_senior_reason, repayment,
)

RATIO_LABEL = "보증금·선순위채권 비율"
RATIO_FORMULA = "(내 보증금 + 근저당 채권최고액 + 선순위 보증금) ÷ 주택가격 × 100"
RATIO_NOTE = "금융기관의 대출 LTV와 다릅니다. 핏홈 기준은 70% 이상 주의, 90% 초과 위험입니다."
LINES = [
    {"pct": 70, "label": "주의 시작", "basis": "핏홈 자체 기준. 70%부터 가격 하락 시 보증금 회수 여력을 다시 점검합니다."},
    {"pct": 80, "label": "참고선", "basis": "집값이 20% 떨어지면 채권과 보증금 합계가 집값에 도달하는 지점입니다."},
    {"pct": 90, "label": "초과 시 위험", "basis": "핏홈 자체 기준. HUG는 별도로 인정한 주택가격과 가입 요건을 적용합니다."},
]
OFFICIAL_TO_PRICE = 1.4  # HUG 공시가격 환산 방식(연립·다세대 등): 주택가격 = 공시가격 × 140%
HUG_DEPOSIT_CAP = 1.26  # 140% × 90%. (보증금 + 선순위채권) 기준이며 공시가격 환산 주택에만 맞다
STRESS_DROP = 0.10  # 집값 하락 가정. 판정에는 쓰지 않고 보여 주기만 한다.
RECENT_OWNERSHIP_DAYS = 90
REGISTRY_FRESH_DAYS = 30

HOUSING_LABELS = {"apartment": "아파트", "villa": "빌라·다세대", "multi": "다가구", "officetel": "오피스텔"}
SOURCE_LABELS = {
    "inspected": "핏홈 점검",
    "submitted": "제출 서류",
    "reviewedPdf": "사용자가 원문 대조",
    "trade": "실거래",
    "public": "공공데이터",
    "registry": "등기부",
    "registryUpload": "제출한 등기부 PDF",
    "input": "입력값",
    "estimate": "추정",
    "report": "제보",
    "request": "확인 요청",
    "none": "미확인",
}
AREA_LABELS = {"rights": "권리관계", "ratio": "보증금과 집값", "landlord": "선순위·체납·보증", "building": "건축물대장", "reports": "미검증 제보"}
# 근거 수준: 서버가 확인한 값만 '서류 확인'이다. 핵심 항목이 모두 통과하고 이 두 수준일 때만 '안심'을 준다.
EVIDENCE_LABELS = {"document": "서류 확인", "reviewed": "원문 대조 입력", "input": "직접 입력", "none": "미확인"}
EVIDENCE_RANK = {"none": 0, "input": 1, "reviewed": 2, "document": 3}
SERVER_REGISTRY_SOURCES = {"registry", "registryUpload"}  # evidence_store.apply_registry가 붙이는 출처
CORE_CHECKS = {"trust", "seizure", "auction", "leaseRegistration", "ownerMatches", "recentOwnership", "registryFresh",
               "mortgage", "ltv", "priceBasis", "priorDeposits", "taxArrears"}
GRADE_LABELS = {"safe": "안심", "caution": "주의", "danger": "위험"}
REQUEST_STATUS_LABELS = {
    "none": "요청 전",
    "requested": "요청함",
    "received": "받음",
    "refused": "거절",
    "noResponse": "무응답",
}


SECTIONS = ("property", "price", "registry", "landlord", "building", "requests", "inspection",
            "auction", "listing", "market", "schedule", "center")
MONEY_FIELDS = (
    ("deposit10k",), ("price", "value10k"), ("price", "official10k"),
    ("registry", "mortgageMax10k"), ("landlord", "priorDeposits10k"),
)
DATE_FIELDS = (("registry", "issuedAt"), ("registry", "lastOwnershipChange"))
# 화면(브라우저)이 주장할 수 있는 집값 출처. "핏홈 점검"은 시연용 예시에서만, "실거래"는 서버가 확인한 뒤에만 인정한다.
CLIENT_PRICE_SOURCES = {"input", "estimate", "trade", "public", "none"}
# 등기·임대인·건물 근거도 서버가 정한다. 화면은 '입력값'만 주장할 수 있고, 등기부 근거는 서버가 발급한
# 근거 번호로만 붙는다(evidence_store). 건물 출처 'public'은 서버가 준 건축HUB 값을 화면이 되돌려 보낸 것이다.
CLIENT_SECTION_SOURCES = {
    "registry": ("source", {"input", "none"}),
    "landlord": ("source", {"input", "none"}),
    "building": ("source", {"input", "public", "none"}),
}
SERVER_ONLY_FIELDS = (("registry", "mortgageSource"), ("registry", "dateSource"), ("registry", "rightsSource"),
                      ("registry", "rightsKeys"), ("landlord", "taxSource"))
# 공시가격·전세 시세 출처. 'public'·'trade'는 서버(movevalue_api.verify_trade_price)가 단지 데이터와 맞을 때만 남긴다.
CLIENT_FIELD_SOURCES = (
    ("price", "officialSource", {"public", "estimate", "input", "none"}),
    ("market", "source", {"trade", "estimate", "input", "none"}),
)
# 위반 표시는 '있음'만 PDF에서 인정한다(build_checks). 화면이 위반을 주장해도 판정이 더 조심스러워질 뿐이다.
CLIENT_VIOLATION_SOURCES = {"input", "reviewedPdf"}
MAX_MONEY_10K = 10_000_000  # 1,000억원. 이보다 크면 단위를 잘못 넣은 것이다.


def validate_input(inp, today: date | None = None) -> dict:
    """요청 본문을 검사해 잘못된 값은 ValueError(→ 400)로 돌려보내고, 믿을 수 없는 출처는 낮춘다."""
    if not isinstance(inp, dict):
        raise ValueError("JSON 객체 필요")
    today = today or date.today()
    scalar = (str, int, float, bool, type(None))
    for key in SECTIONS:
        if key in inp and inp[key] is not None and not isinstance(inp[key], dict):
            raise ValueError(f"{key}: 객체 필요")
        for field, value in (inp.get(key) or {}).items():
            if not isinstance(value, scalar):
                raise ValueError(f"{key}.{field}: 숫자 또는 문자열 필요")
    for key in ("deposit10k", "key", "isDemo", "asOf", "feedbackCount"):
        if not isinstance(inp.get(key), scalar):
            raise ValueError(f"{key}: 숫자 또는 문자열 필요")
    if "history" in inp and not isinstance(inp["history"], (list, type(None))):
        raise ValueError("history: 배열 필요")
    for event in inp.get("history") or []:
        if not isinstance(event, dict) or not all(isinstance(v, scalar) for v in event.values()):
            raise ValueError("history 항목: {date, kind, title, detail} 객체 필요")
    for path in MONEY_FIELDS:
        holder = inp if len(path) == 1 else (inp.get(path[0]) or {})
        value = holder.get(path[-1])
        if value in (None, ""):
            continue
        number = _num(value)
        label = ".".join(path)
        if number is None:
            raise ValueError(f"{label}: 숫자(만원 단위) 필요")
        if number < 0:
            raise ValueError(f"{label}: 0 이상 필요")
        if number > MAX_MONEY_10K:
            raise ValueError(f"{label} 값 과다 · 만원 단위 확인 필요")
    # 주소만으로 연 리포트는 서류부터 확인할 수 있게 두고, 보증금이 없으면 금액 판정을 보류한다.
    if _num(inp.get("deposit10k")) == 0:
        raise ValueError("판정에 필요한 값 · 보증금(deposit10k, 만원) 0 초과")
    # 판정 기준일은 서버가 정한다. 화면이 과거 asOf를 보내 오래된 등기부를 '최신'으로 만들 수 있었다(Astra-03).
    # 시연용 예외도 두지 않는다. isDemo 문자열 "false"가 참으로 읽혀 과거 기준일이 통과했다(재점검 Astra-03).
    if "asOf" in inp:
        inp = {k: v for k, v in inp.items() if k != "asOf"}
    price = inp.get("price") or {}
    if _num(price.get("value10k")) == 0 and price.get("basis", "market") != "official":
        raise ValueError("집값(price.value10k): 0 초과 필요")
    for section, key in DATE_FIELDS:
        raw = (inp.get(section) or {}).get(key)
        if raw in (None, ""):
            continue
        parsed = _date(raw)
        if parsed is None:
            raise ValueError(f"{section}.{key}: YYYY-MM-DD 날짜 필요")
        if parsed > today:
            raise ValueError(f"{section}.{key}: 오늘({today.isoformat()}) 보다 늦은 날짜 불가")
    downgraded = []
    source = price.get("source")
    if source is not None and source not in CLIENT_PRICE_SOURCES:
        # 'inspected'는 isDemo로도 인정하지 않는다: isDemo는 화면이 정하는 값이라 서버 근거가 될 수 없다.
        inp = {**inp, "price": {**price, "source": "input"}}
        downgraded.append(f"{source}→input")
    for section, field in SERVER_ONLY_FIELDS:
        holder = inp.get(section) or {}
        if field in holder:
            downgraded.append(f"{section}.{field}:{holder[field]}→삭제")
            inp = {**inp, section: {k: v for k, v in holder.items() if k != field}}
    for section, (field, allowed) in CLIENT_SECTION_SOURCES.items():
        holder = inp.get(section) or {}
        claimed = holder.get(field)
        if claimed is not None and claimed not in allowed:
            downgraded.append(f"{section}.{field}:{claimed}→input")
            inp = {**inp, section: {**holder, field: "input"}}
        elif claimed is None and section == "registry" and holder:
            # 출처가 빠진 등기 값을 '등기부'로 표시하던 기본값을 막는다.
            inp = {**inp, section: {**holder, field: "input"}}
    for section, field, allowed in CLIENT_FIELD_SOURCES:
        holder = inp.get(section) or {}
        claimed = holder.get(field)
        if claimed is not None and claimed not in allowed:
            downgraded.append(f"{section}.{field}:{claimed}→input")
            inp = {**inp, section: {**holder, field: "input"}}
    building = inp.get("building") or {}
    violation_source = building.get("violationSource")
    if violation_source not in (None, *CLIENT_VIOLATION_SOURCES):
        downgraded.append(f"building.violationSource:{violation_source}→input")
        inp = {**inp, "building": {**building, "violationSource": "input"}}
    elif violation_source is None and building.get("violation") not in (None, "", "unknown"):
        # 위반 여부를 보냈는데 근거가 없으면 건물 출처('공공데이터')를 빌리지 않고 입력값으로 본다.
        inp = {**inp, "building": {**building, "violationSource": "input"}}
    if downgraded:
        inp = {**inp, "sourceDowngraded": ", ".join(downgraded)}
    return inp


def server_rights_keys(registry: dict) -> set[str]:
    """evidence_store.apply_registry가 등기부에서 읽어 덮어쓴 권리 항목. 서버만 설정한다(SERVER_ONLY_FIELDS)."""
    if registry.get("rightsSource") not in {"registry", "registryUpload"}:
        return set()
    return {k for k in str(registry.get("rightsKeys") or "").split(",") if k}


def _num(value) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None  # "nan"·"inf"는 숫자로 보지 않는다


def _tri(value) -> str:
    return value if value in {"yes", "no"} else "unknown"


def _amount(value) -> float | None:
    amount = _num(value)
    return amount if amount is not None and amount >= 0 else None


def _date(value) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def money(value_10k: float | None) -> str:
    if value_10k is None:
        return "미확인"
    amount = int(round(value_10k))
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    eok, man = divmod(amount, 10000)
    if eok and man:
        return f"{sign}{eok}억 {man:,}만원"
    if eok:
        return f"{sign}{eok}억원"
    return f"{sign}{man:,}만원"


def _check(area, check_id, label, standard, value, result, source, note=""):
    return {
        "id": check_id,
        "area": area,
        "areaLabel": AREA_LABELS[area],
        "label": label,
        "standard": standard,
        "value": value,
        "result": result,
        "source": source,
        "sourceLabel": SOURCE_LABELS.get(source, source),
        "note": note,
    }


def house_price(price: dict) -> tuple[float | None, str, str]:
    """(주택가격 만원, 산정 근거 문구, 출처)."""
    basis = price.get("basis") or "market"
    value = _amount(price.get("value10k"))
    official = _amount(price.get("official10k"))
    source = price.get("source") or "input"
    if basis == "official":
        if not official:
            return None, "공시가격 미입력", "none"
        return official * OFFICIAL_TO_PRICE, f"공시가격 {money(official)} × 140% (HUG 공시가격 환산 방식)", source
    if not value:
        return None, "집값 미입력", "none"
    label = {"market": "시세·감정가", "trade": "실거래가"}.get(basis, "시세")
    return value, f"{label} {money(value)}", source


def ltv_block(inp: dict, *, confirmed_prior_deposits10k=None, today: date | None = None) -> dict:
    today = today or date.today()
    housing = (inp.get("property") or {}).get("housingType") or "villa"
    deposit = _amount(inp.get("deposit10k"))
    price_input = inp.get("price") or {}
    price, price_label, price_source = house_price(price_input)
    market_basis = (price_input.get("basis") or "market") in {"market", "trade"}
    rent_ratio = round(deposit / price * 100, 1) if market_basis and price and price_source != "none" and deposit is not None else None
    registry = inp.get("registry") or {}
    landlord = inp.get("landlord") or {}
    mortgage = _amount(registry.get("mortgageMax10k"))
    mortgage_hold = ""
    # 근저당은 언제 열람한 등기부의 값인지 알아야 쓴다. 열람일이 없거나 30일을 넘으면 계산을 멈춘다.
    issued = _date(registry.get("issuedAt"))
    if mortgage is not None:
        if issued is None:
            mortgage, mortgage_hold = None, "등기부 열람일 없음 → 근저당 금액 미반영. 열람일 입력 필요"
        elif not 0 <= (today - issued).days <= REGISTRY_FRESH_DAYS:
            mortgage, mortgage_hold = None, f"열람 후 {REGISTRY_FRESH_DAYS}일 초과 등기부 → 근저당 금액 미반영"
    # 선순위가 없다는 확인(0)과 미입력은 다르다. 다가구의 직접 입력은 사용하지 않는다.
    confirmed = _amount(confirmed_prior_deposits10k)
    typed = None if housing == "multi" else _amount(landlord.get("priorDeposits10k"))
    conflict = confirmed is not None and typed is not None and confirmed != typed
    # 값이 다르면 추정을 보류하되, 둘 중 큰 금액의 위험 신호는 유지한다.
    prior = max(confirmed, typed) if conflict else confirmed if confirmed is not None else typed
    pending = prior is None or conflict
    debt = None if pending or mortgage is None or deposit is None else mortgage + prior + deposit
    can_price = bool(price) and debt is not None
    # 금액 기준으로 먼저 판정한다. 90.001%를 소수 첫째 자리에서 90.0%로 낮춰 판단하지 않는다.
    ratio_result, ratio, ratio_text = "unknown", None, ""
    if can_price:
        ratio_result = "pass" if debt * 100 < price * 70 else "danger" if debt * 100 > price * 90 else "caution"
        ratio = round(debt / price * 100, 1)
        ratio_text = f"{ratio}%"
        if ratio == 70 and ratio_result == "pass":
            ratio_text = "70% 미만"
        elif ratio == 90 and ratio_result == "danger":
            ratio_text = "90% 초과"
    stress = round(debt / (price * (1 - STRESS_DROP)) * 100, 1) if can_price else None
    headroom = {
        str(line["pct"]): (round(price * line["pct"] / 100 - debt) if can_price else None) for line in LINES
    }
    return {
        "price10k": round(price) if price else None,
        "priceLabel": price_label,
        "priceSource": price_source,
        "priceSourceLabel": SOURCE_LABELS.get(price_source, price_source),
        "mortgage10k": mortgage,
        "mortgagePending": mortgage is None,
        "mortgageHoldReason": mortgage_hold,
        "rentToMarketPct": rent_ratio,
        "prior10k": prior,
        "priorConflict": conflict,
        "priorConfirmed": confirmed is not None and not conflict,
        "priorDepositPending": pending,
        "deposit10k": deposit,
        "debt10k": round(debt) if debt is not None else None,
        "ratioPct": ratio,
        "ratioLabel": RATIO_LABEL,
        "ratioFormula": RATIO_FORMULA,
        "ratioNote": RATIO_NOTE,
        "ratioResult": ratio_result,
        "ratioText": ratio_text,
        "stressDropPct": int(STRESS_DROP * 100),
        "stressRatioPct": stress,
        "isLowerBound": mortgage is None or pending,
        "lines": LINES,
        "headroom10k": headroom,
    }


def build_checks(inp: dict, ltv: dict, today: date) -> list[dict]:
    prop = inp.get("property") or {}
    housing = prop.get("housingType") or "villa"
    registry = inp.get("registry") or {}
    landlord = inp.get("landlord") or {}
    building = inp.get("building") or {}
    price = inp.get("price") or {}
    requests = inp.get("requests") or {}
    reg_source = registry.get("source") or "input"
    land_source = landlord.get("source") or "input"
    bld_source = building.get("source") or "input"
    checks: list[dict] = []

    def tri_check(area, key, label, standard, present_result, src, note=""):
        state = _tri(registry.get(key) if area == "rights" else None)
        value = {"yes": "있음", "no": "없음", "unknown": "미확인"}[state]
        result = {"yes": present_result, "no": "pass", "unknown": "unknown"}[state]
        checks.append(_check(area, key, label, standard, value, result, src if state != "unknown" else "none", note))

    # 권리관계 (등기부 갑구·을구). 서버가 등기부에서 실제로 읽은 항목(rightsKeys)만 출처가 등기부다.
    def rights_source(key: str) -> str:
        return registry["rightsSource"] if key in server_rights_keys(registry) else reg_source

    tri_check("rights", "trust", "신탁등기", "갑구에 신탁등기가 없을 것", "danger", rights_source("trust"),
              "신탁원부에서 임대 권한과 수탁자 동의 여부를 확인하세요.")
    tri_check("rights", "seizure", "압류·가압류", "갑구에 압류·가압류가 없을 것", "danger", rights_source("seizure"))
    tri_check("rights", "auction", "경매개시결정", "경매개시결정 기록이 없을 것", "danger", rights_source("auction"))
    tri_check("rights", "leaseRegistration", "임차권등기", "을구에 임차권등기가 없을 것", "danger",
              rights_source("leaseRegistration"), "이전 임차인의 보증금 반환 여부와 등기 말소 사유를 확인하세요.")

    owner = _tri(registry.get("ownerMatches"))
    checks.append(_check(
        "rights", "ownerMatches", "소유자와 계약 상대", "등기부 소유자와 계약하는 임대인이 같을 것",
        {"yes": "일치", "no": "불일치", "unknown": "미확인"}[owner],
        {"yes": "pass", "no": "danger", "unknown": "unknown"}[owner],
        reg_source if owner != "unknown" else "none",
        "대리인 계약 시 위임장·인감증명서 확인 필요" if owner != "yes" else "",
    ))

    changed = _date(registry.get("lastOwnershipChange"))
    if changed is None:
        checks.append(_check("rights", "recentOwnership", "최근 소유권 이전",
                             f"최근 {RECENT_OWNERSHIP_DAYS}일 내 소유권 변동 확인(핏홈 기준)",
                             "미확인", "unknown", "none"))
    else:
        days = (today - changed).days
        recent = 0 <= days <= RECENT_OWNERSHIP_DAYS
        checks.append(_check(
            "rights", "recentOwnership", "최근 소유권 이전",
            f"최근 {RECENT_OWNERSHIP_DAYS}일 내 소유권 변동 확인(핏홈 기준)",
            f"{changed.isoformat()} ({days}일 전)", "caution" if recent else "pass", reg_source,
            "계약 전 매매 동시 진행 여부와 새 소유자의 임대 권한을 확인하세요." if recent else "",
        ))

    issued = _date(registry.get("issuedAt"))
    if issued is None:
        checks.append(_check("rights", "registryFresh", "등기부 열람일", f"열람 후 {REGISTRY_FRESH_DAYS}일 이내인지 확인(핏홈 기준)",
                             "열람일 확인 필요" if registry.get("issuedAt") else "미열람", "unknown", "none"))
    else:
        age = (today - issued).days
        checks.append(_check(
            "rights", "registryFresh", "등기부 열람일", f"열람 후 {REGISTRY_FRESH_DAYS}일 이내인지 확인(핏홈 기준)",
            f"{issued.isoformat()} ({age}일 전)" if age >= 0 else f"{issued.isoformat()} (미래 날짜)",
            "pass" if 0 <= age <= REGISTRY_FRESH_DAYS else "caution", registry.get("dateSource") or reg_source,
            "계약 직전과 잔금 지급 직전에 새 등기 내역을 확인하세요.",
        ))

    # 가격·비율
    ratio = ltv["ratioPct"]
    deposit = ltv["deposit10k"]
    pending_reason = pending_senior_reason(ltv)
    if pending_reason or deposit is None:
        price_value = ltv["price10k"]
        known_debt = (deposit or 0) + (ltv["mortgage10k"] or 0) + (ltv["prior10k"] or 0)
        already_excessive = price_value and known_debt > price_value * 0.90
        missing = pending_reason or DEPOSIT_MISSING_LABEL
        checks.append(_check("ratio", "ltv", RATIO_LABEL, "근저당·선순위 보증금·계약 보증금 확인 후 계산",
                             missing, "danger" if already_excessive else "unknown", "none",
                             "현재 파악한 금액만으로 90% 초과(핏홈 위험 기준)" if already_excessive else RATIO_NOTE))
    elif ratio is None:
        checks.append(_check("ratio", "ltv", RATIO_LABEL, RATIO_FORMULA,
                             "집값 미입력", "unknown", "none"))
    else:
        result, value = ltv["ratioResult"], ltv["ratioText"]
        checks.append(_check("ratio", "ltv", RATIO_LABEL,
                             RATIO_FORMULA,
                             value, result, ltv["priceSource"],
                             f"{RATIO_NOTE} 집값이 {ltv['stressDropPct']}% 내리면 {ltv['stressRatioPct']}%로 추정됩니다."))
    mortgage = ltv["mortgage10k"]
    checks.append(_check("ratio", "mortgage", "근저당 채권최고액", "등기부 을구의 근저당 합계를 확인할 것",
                         money(mortgage), "pass" if mortgage is not None else "unknown",
                         (registry.get("mortgageSource") or reg_source) if mortgage is not None else "none",
                         ltv["mortgageHoldReason"]))
    price_source = ltv["priceSource"]
    # 추정 집값은 위험 신호가 아니라 아직 확인하지 않은 값이다(주의 대신 확인 필요).
    checks.append(_check("ratio", "priceBasis", "집값 근거", "집값이 확인된 값일 것(추정 아님)",
                         ltv["priceLabel"],
                         "unknown" if price_source in {"none", "estimate"} else "pass",
                         price_source))
    if housing not in {"apartment", "officetel"}:
        # 공시가격 환산 방식을 적용할 때는 선순위채권과 보증금을 함께 본다.
        standard = "보증금 + 선순위채권이 공시가격의 126% 이하일 것 (HUG 공시가격 환산 방식)"
        official = _amount(price.get("official10k"))
        if official and ltv["debt10k"] is not None:
            total = deposit + ltv["mortgage10k"] + ltv["prior10k"]
            over = total > official * HUG_DEPOSIT_CAP
            checks.append(_check("ratio", "hug126", "공시가격 대비 보증금", standard,
                                 f"{round(total / official * 100, 1)}%", "caution" if over else "pass",
                                 price.get("officialSource") or price_source,
                                 "초과 시 HUG 반환보증 한도 초과로 가입 어려울 수 있음(최종은 HUG 심사)" if over else ""))
        else:
            missing = DEPOSIT_MISSING_LABEL if deposit is None else pending_reason or "공시가격 미입력"
            checks.append(_check("ratio", "hug126", "공시가격 대비 보증금", standard, missing, "unknown", "none"))

    gap_result, gap_value = market_gap_check(inp, deposit)
    checks.append(_check("ratio", "marketGap", "시세 대비 보증금", "주변 전세 시세보다 10% 초과 시 주의(핏홈 기준)",
                         gap_value, gap_result, ((inp.get("market") or {}).get("source") or "none") if gap_result != "unknown" else "none",
                         "면적과 층, 계약 시점이 비슷한 전세 실거래와 다시 비교하세요." if gap_result == "caution" else ""))

    # 임대인
    prior = ltv["prior10k"]
    multi = housing == "multi"
    if ltv["priorConflict"]:
        prior_note = "제출 서류와 입력한 금액이 다릅니다. 기준일과 해당 호실을 다시 대조하세요."
    elif multi:
        prior_note = "다가구는 한 건물의 여러 임차인이 배당에 참여할 수 있어 건물 전체 합계가 필요합니다."
    else:
        prior_note = "확정일자 부여현황과 전입세대확인서를 대조하고 선순위가 없으면 0을 입력하세요."
    checks.append(_check(
        "landlord", "priorDeposits", "선순위 보증금(다가구)" if multi else "선순위 보증금",
        "건물 전체에서 내 앞 순위 보증금 합계를 확인할 것" if multi else "해당 호실에 앞선 임차보증금이 있는지 확인",
        "서류·입력 금액 불일치" if ltv["priorConflict"] else money(prior),
        "caution" if ltv["priorConflict"] else "pass" if prior is not None else "unknown",
        "submitted" if ltv["priorConfirmed"] else land_source if prior is not None else "none",
        prior_note,
    ))
    tax = _tri(landlord.get("taxArrears"))
    checks.append(_check("landlord", "taxArrears", "임대인 세금 체납", "국세·지방세 체납이 없을 것",
                         {"yes": "체납 있음", "no": "체납 없음", "unknown": "미확인"}[tax],
                         {"yes": "danger", "no": "pass", "unknown": "unknown"}[tax],
                         (landlord.get("taxSource") or land_source) if tax != "unknown" else "none",
                         "법정기일이 내 확정일자보다 빠른 세금은 보증금보다 먼저 배당될 수 있음. 해당 주택 당해세라도 대항요건 구비·확정일자가 법정기일보다 앞서면 2023년 개정 특례로 그 세금 배분액 한도에서 보증금 우선 배분(선순위 저당권 몫은 그대로)"))
    guarantee = _tri(landlord.get("guaranteeEligible"))
    if (pending_reason or deposit is None) and guarantee == "yes":
        guarantee = "unknown"
    checks.append(_check("landlord", "guaranteeEligible", "전세보증보험 가입", "HUG 등 반환보증 가입이 가능할 것",
                         {"yes": "가능", "no": "불가", "unknown": "미확인"}[guarantee],
                         {"yes": "pass", "no": "caution", "unknown": "unknown"}[guarantee],
                         land_source if guarantee != "unknown" else "none"))
    refused = [REQUEST_TITLES[k] for k, v in requests.items() if v in {"refused", "noResponse"} and k in REQUEST_TITLES]
    responses = [v for k, v in requests.items() if k in REQUEST_TITLES and v != "none"]
    received = bool(responses) and all(v == "received" for v in responses)
    checks.append(_check("landlord", "requestRefusals", "서류 요청 응답", "요청한 서류의 회신 여부",
                         ", ".join(refused) + " 거절·무응답" if refused else "회신 완료" if received else "회신 대기" if responses else "요청 전",
                         "caution" if refused else "pass" if received else "unknown", "request",
                         "미제출 사유와 대체 서류를 확인하세요." if refused else ""))

    # 건물
    use = building.get("use") or "unknown"
    checks.append(_check("building", "use", "건축물 용도", "건축물대장상 주거용일 것",
                         {"residential": "주거용", "nonresidential": "비주거(근린생활시설 등)", "unknown": "미확인"}.get(use, "미확인"),
                         {"residential": "pass", "nonresidential": "caution"}.get(use, "unknown"),
                         bld_source if use in {"residential", "nonresidential"} else "none",
                         building.get("ledgerNote")
                         or ("근린생활시설 개조 주택은 보증보험·전세대출 제한 가능" if use == "nonresidential" else "")))
    violation = _tri(building.get("violation"))
    violation_source = building.get("violationSource") or bld_source
    # The PDF reader can identify an explicit violation; absence of that mark cannot confirm a clean building.
    if violation_source == "reviewedPdf" and violation != "yes":
        violation = "unknown"
    # 의도된 동작: 위반 '없음'은 서버가 건축물대장에서 읽은 근거가 아직 없어 서류 확인이 될 수 없다. 서버가 보관한
    # 건축물대장 근거 경로가 생기기 전까지 빌라·다가구는 위반건축물이 핵심 공백으로 남아 '안심'에 이르지 못한다.
    checks.append(_check("building", "violation", "위반건축물", "건축물대장에 위반건축물 표시가 없을 것",
                         {"yes": "위반건축물", "no": "해당 없음", "unknown": "미확인"}[violation],
                         {"yes": "caution", "no": "pass", "unknown": "unknown"}[violation],
                         violation_source if violation != "unknown" else "none"))

    # 제보
    reports = max(0, int(_num(inp.get("feedbackCount")) or 0))
    checks.append(_check("reports", "feedback", "미검증 제보", "확인 가능한 원문과 사실관계 대조",
                         f"{reports}건" if reports else "등록된 제보 없음", "unknown",
                         "report" if reports else "none",
                         "검증되지 않은 제보의 유무와 건수는 등급에 반영하지 않습니다."))
    assign_evidence(inp, ltv, checks)
    return checks


def _weakest(*levels: str) -> str:
    return min(levels, key=EVIDENCE_RANK.__getitem__)


def price_evidence(price: dict, ltv: dict) -> str:
    """집값 근거 수준. 서버가 확인한 실거래·공시가격 API 값만 서류 확인이다."""
    source = ltv["priceSource"]
    if source in {"none", "estimate"}:
        return "none"
    if (price.get("basis") or "market") == "official":
        # 공시가격 출처는 verify_trade_price가 서버 단지 데이터와 맞을 때만 'public'으로 남긴다.
        return "document" if price.get("officialSource") == "public" else "input"
    return "document" if source == "trade" else "input"


def assign_evidence(inp: dict, ltv: dict, checks: list[dict]) -> None:
    """각 항목에 핵심 여부(core)와 근거 수준(evidence)을 단다."""
    housing = (inp.get("property") or {}).get("housingType") or "villa"
    registry = inp.get("registry") or {}
    landlord = inp.get("landlord") or {}
    building = inp.get("building") or {}
    price = inp.get("price") or {}
    market = inp.get("market") or {}
    by_id = {c["id"]: c for c in checks}
    mortgage_doc = registry.get("mortgageSource") in SERVER_REGISTRY_SOURCES
    # 갑구는 서버가 등기부에서 읽은 항목만 서류 확인, 같은 등기부 원문을 반영한 상태에서 사용자가 체크했으면 원문 대조 입력.
    # 소유자 일치·소유권 이전일은 서버가 읽지 않으므로(개인정보) 원문 대조 입력이 최선이다.
    read_keys = server_rights_keys(registry)
    user_checked = "reviewed" if mortgage_doc else "input"

    def rights(key: str) -> str:
        return "document" if key in read_keys else user_checked
    mortgage = "none" if ltv["mortgage10k"] is None else "document" if mortgage_doc else "input"
    price_level = price_evidence(price, ltv)
    prior = "none" if ltv["prior10k"] is None else "document" if ltv["priorConfirmed"] else "input"
    official = price.get("officialSource")
    official_level = "document" if official == "public" else "none" if official in {"estimate", "none"} else "input"
    gap_source = market.get("source")
    levels = {
        **{key: rights(key) for key in ("trust", "seizure", "auction", "leaseRegistration", "ownerMatches", "recentOwnership")},
        "registryFresh": "document" if registry.get("dateSource") in SERVER_REGISTRY_SOURCES else "input",
        "mortgage": mortgage,
        "ltv": _weakest(mortgage, price_level, prior),
        "priceBasis": price_level,
        "hug126": _weakest(official_level, mortgage, prior),
        "marketGap": "document" if gap_source == "trade" else "none" if gap_source in {None, "estimate", "none"} else "input",
        "priorDeposits": prior,
        "taxArrears": "document" if landlord.get("taxSource") == "submitted" and landlord.get("taxArrears") == "no" else "input",
        "guaranteeEligible": "input",
        "requestRefusals": "input",
        "use": "document" if building.get("source") == "public" else "input",  # verify_trade_price가 건축물대장 값으로 바꾼 용도
        "violation": "reviewed" if building.get("violationSource") == "reviewedPdf" else "input",
        "feedback": "input",
    }
    core = set(CORE_CHECKS)
    if housing not in {"apartment", "officetel"}:
        core.update({"hug126", "use", "violation"})
    for check_id, check in by_id.items():
        level = "none" if check["result"] == "unknown" else levels.get(check_id, "input")
        check.update(core=check_id in core, evidence=level, evidenceLabel=EVIDENCE_LABELS[level],
                     needsEvidence=check_id in core and level not in {"document", "reviewed"}, documentIds=[])


def core_gaps(checks: list[dict]) -> list[dict]:
    """안심을 막는 핵심 항목: 아직 모르거나, 직접 입력만 있는 항목."""
    return [c for c in checks if c["needsEvidence"]]


REQUEST_TITLES = {
    "fixedDate": "확정일자 부여현황",
    "taxCert": "국세·지방세 납세증명서",
    "moveIn": "전입세대확인서",
    "registryLatest": "최신 등기부등본",
    "guarantee": "보증보험 가입 가능 여부",
    "ownerId": "임대인 신분증·위임장",
}


def build_requests(inp: dict, checks_by_id: dict) -> list[dict]:
    housing = (inp.get("property") or {}).get("housingType") or "villa"
    status = inp.get("requests") or {}
    address = (inp.get("property") or {}).get("address") or "해당 주택"
    items = []

    def add(key, to, why, legal, needed):
        if not needed and status.get(key, "none") == "none":
            return
        items.append({
            "id": key,
            "title": REQUEST_TITLES[key],
            "to": to,
            "why": why,
            "legal": legal,
            "status": status.get(key, "none"),
            "statusLabel": REQUEST_STATUS_LABELS.get(status.get(key, "none"), "요청 전"),
            "template": (
                f"안녕하세요. {address} 전세 계약을 검토 중인 임차인입니다. "
                f"계약 전 확인을 위해 {REQUEST_TITLES[key]}을(를) 보여주시거나 열람에 동의해 주실 수 있을까요? "
                f"근거: {legal}. 확인이 어려우시면 사유를 알려주세요."
            ),
        })

    add("fixedDate", "임대인·중개사", "내 앞 순위 세입자 보증금 규모 확인",
        "주택임대차보호법 제3조의7(임대인 정보 제시 의무)",
        checks_by_id["priorDeposits"]["needsEvidence"])
    add("taxCert", "임대인", "체납 세금의 내 보증금 우선 배당 여부 확인",
        "주택임대차보호법 제3조의7(정보 제시), 국세징수법 제108조·지방세징수법 제5조(납세증명서)",
        checks_by_id["taxArrears"]["needsEvidence"])
    add("moveIn", "임대인·중개사", "기 전입 세대 유무 확인",
        "주민등록법 제29조의2(전입세대확인서). 계약 전에는 소유자 위임·협조 필요, 계약 후 임차인은 직접 신청 가능", housing == "multi")
    add("registryLatest", "직접 열람(인터넷등기소)", "그사이 근저당·압류 신규 설정 여부 확인",
        "부동산등기법 제19조(누구나 열람 가능)",
        checks_by_id["registryFresh"]["result"] == "caution" or checks_by_id["registryFresh"]["needsEvidence"]
        or checks_by_id["mortgage"]["needsEvidence"])
    add("guarantee", "HUG·중개사", "보증보험 가입 가능해야 보증금 반환 안전판 확보",
        "HUG 전세보증금반환보증 가입 요건", checks_by_id["guaranteeEligible"]["result"] == "unknown")
    add("ownerId", "임대인", "계약 상대의 실제 소유자 여부 확인",
        "대리 계약 시 위임장·인감증명서 확인(실무 권고)", checks_by_id["ownerMatches"]["result"] != "pass")
    return items


def build_stages(checks_by_id: dict, ltv: dict) -> list[dict]:
    mortgage = ltv.get("mortgage10k") or 0
    trust = checks_by_id["trust"]["result"] == "danger"
    return [
        {"id": "beforeDeposit", "label": "가계약금 보내기 전", "items": [
            {"id": "registry", "text": "등기부를 직접 열람해 소유자·근저당·신탁·압류 확인"},
            {"id": "ltv", "text": "보증금과 선순위채권 합계가 주택가격의 70% 이상인지 확인(핏홈 주의 기준)"},
            {"id": "requests", "text": "확인 요청 서류(확정일자 부여현황·납세증명서) 받기"},
            # B010: 판결로 확인된 동시진행·명의 이전 구조와 단속에서 드러난 무등록 중개에 대응하는 질문
            {"id": "concurrentSale", "text": "매매와 전세를 동시에 진행하는지, 계약 뒤 소유자가 바뀔 계획이 있는지 묻고 답을 기록하기"},
            {"id": "roles", "text": "분양 담당·등기부 소유자·중개 담당자가 누구인지, 상담한 사람이 계약서의 중개사와 같은지 확인하기"},
            *([{"id": "trustDoc", "text": "신탁원부와 신탁회사 동의서 확인 (없으면 계약하지 않기)"}] if trust else []),
        ]},
        {"id": "contractDay", "label": "계약 당일", "items": [
            {"id": "owner", "text": "신분증으로 등기부 소유자 본인인지 확인, 대리인이면 위임장·인감증명서"},
            {"id": "account", "text": "계약금은 등기부 소유자 명의 계좌로만 이체"},
            {"id": "clauses", "text": "추천 특약을 계약서에 넣기"},
        ]},
        {"id": "beforeBalance", "label": "잔금 직전", "items": [
            {"id": "registryAgain", "text": "등기부 다시 열람 — 그사이 새 근저당·소유권 이전이 없는지"},
            *([{"id": "release", "text": f"근저당({money(mortgage)}) 말소 접수 확인"}] if mortgage else []),
            {"id": "guarantee", "text": "보증보험 가입 가능 여부·사전 한도 확인 (본심사·가입은 입주·전입신고 뒤)"},
        ]},
        {"id": "moveInDay", "label": "전입 당일", "items": [
            {"id": "moveIn", "text": "이사(주택 인도)와 전입신고를 마치고 확정일자도 받기. 대항력은 인도·전입 모두 완료한 다음 날 0시부터, 우선변제는 확정일자까지 구비해야 발생"},
            {"id": "registryNextDay", "text": "다음 날 등기부를 한 번 더 열람해 당일 새 근저당이 없는지 확인"},
        ]},
    ]


def build_clauses(inp: dict, checks_by_id: dict, ltv: dict) -> list[dict]:
    housing = (inp.get("property") or {}).get("housingType") or "villa"
    clauses = [
        {"title": "권리 변동 금지",
         "text": "임대인은 임차인의 전입신고 예정일 다음 날까지 근저당권 등 담보권을 설정하지 않으며, 소유권 이전 등 임차인의 권리를 해치는 행위를 하지 않는다. 위반 시 임차인은 계약을 해제할 수 있으며 임대인은 받은 금액 전부를 즉시 반환한다.",
         "reason": "대항력은 주택 인도·전입신고 완료 다음 날 0시 발생, 근저당은 등기 완료 시 접수 시점부터 효력 발생",
         "basis": "주택임대차표준계약서 권고 특약(전입신고 다음 날까지 담보권 설정 금지). 소유권 이전 금지는 FitHome 추가 예시"},
        {"title": "제시 정보와 다를 때 해제",
         "text": "임대인이 제시한 선순위 보증금·체납 정보가 사실과 다른 경우 임차인은 계약을 해제할 수 있고, 임대인은 받은 금액 전부를 반환한다.",
         "reason": "제시 정보가 사실과 다를 때 계약 해제 가능하도록 특약으로 규정", "basis": "주택임대차표준계약서(2023) 권고 특약"},
    ]
    if (ltv.get("mortgage10k") or 0) > 0:
        clauses.append({"title": "근저당 말소",
                        "text": f"임대인은 잔금 지급과 동시에 등기부 을구의 근저당권(채권최고액 {money(ltv['mortgage10k'])})을 말소 신청하고, 말소 접수증을 임차인에게 교부한다.",
                        "reason": "내 대항요건·확정일자보다 먼저 등기된 근저당 잔존 시 경매 때 내 보증금보다 먼저 배당(소액임차인 최우선변제 보호액은 예외). 말소 신청 후 실제 말소 여부도 등기부로 확인 필요", "basis": "실무 권고(당사자 합의 특약)"})
    if checks_by_id["guaranteeEligible"]["result"] != "pass":
        clauses.append({"title": "보증보험 가입 불가 시 해제",
                        "text": "임차인이 전세보증금반환보증에 가입할 수 없는 경우 계약을 해제할 수 있으며, 임대인은 받은 금액 전부를 반환한다.",
                        "reason": "보증보험 불가 시 반환보증 안전판 사용 불가(대항력·우선변제권은 법정 요건대로 유지). 가입 불가만으로 법률상 해제권 미발생 → 특약으로 규정", "basis": "실무 권고(표준계약서 공식 조항 아님)"})
    if housing == "multi":
        clauses.append({"title": "선순위 보증금 고지",
                        "text": "임대인은 계약일 현재 이 건물의 선순위 임대차보증금 총액을 고지하며, 고지 금액과 다른 사실이 확인되면 임차인은 계약을 해제할 수 있다.",
                        "reason": "다가구는 나보다 먼저 대항요건·확정일자를 갖춘 세대의 보증금이 먼저 배당될 수 있음", "basis": "실무 권고(당사자 합의 특약)"})
    return clauses


def history_summary(events: list[dict]) -> dict:
    owners = [e for e in events if e.get("kind") == "ownership"]
    mortgages = [e for e in events if e.get("kind") in {"mortgage", "mortgageRelease"}]
    cautions = [e for e in events if e.get("kind") in {"trust", "seizure", "auction", "leaseRegistration", "report"}]
    last_owner = max((e.get("date", "") for e in owners), default="")
    return {
        "ownershipChanges": len(owners),
        "lastOwnershipChange": last_owner or None,
        "mortgageEvents": len(mortgages),
        "cautionEvents": [e.get("title") for e in cautions],
    }


def evaluate(inp: dict, today: date | None = None, *, confirmed_prior_deposits10k=None) -> dict:
    today = today or _date(inp.get("asOf")) or date.today()
    ltv = ltv_block(inp, confirmed_prior_deposits10k=confirmed_prior_deposits10k, today=today)
    checks = build_checks(inp, ltv, today)
    by_id = {c["id"]: c for c in checks}
    counts = {k: sum(1 for c in checks if c["result"] == k) for k in ("pass", "caution", "danger", "unknown")}
    gaps = core_gaps(checks)
    # 한 건의 중대 신호를 다른 체크 수로 상쇄하지 않는다. 추가 항목의 미확인은 등급에 영향이 없다.
    dangers = [c for c in checks if c["result"] == "danger"]
    cautions = [c for c in checks if c["result"] == "caution"]
    if dangers:
        grade, rule = "danger", "danger_signal"
        headline = f"{dangers[0]['label']} 확인 필요. 계약을 보류하세요."
    elif cautions:
        grade, rule = "caution", "caution_signal"
        headline = f"{cautions[0]['label']} 항목을 계약 전에 다시 확인하세요."
    elif gaps:
        grade, rule = "caution", "missing_evidence"
        headline = f"필수 항목 {len(gaps)}개의 근거를 확인해야 합니다."
        if ltv["priorDepositPending"] and (inp.get("property") or {}).get("housingType") == "multi":
            headline = "선순위 보증금 미확인 · 집주인에게 건물 전체 선순위 자료를 요청하세요."
    else:
        grade, rule = "safe", "cleared"
        headline = "확인한 필수 서류 범위에서 위험 신호가 없습니다."
    reasons = (dangers + cautions + [c for c in gaps if c["result"] not in {"danger", "caution"}])[:3]
    essential = [c for c in checks if c["core"]]
    decision = {
        "rule": rule,
        "summary": "위험 신호가 하나라도 있으면 위험, 주의 신호가 있거나 필수 근거가 부족하면 주의입니다. 필수 근거를 모두 확인하고 위험·주의 신호가 없을 때만 안심입니다.",
        "essentialTotal": len(essential),
        "essentialVerified": len(essential) - len(gaps),
        "supplementalTotal": len(checks) - len(essential),
        "dangerIds": [c["id"] for c in dangers],
        "cautionIds": [c["id"] for c in cautions],
        "missingEvidenceIds": [c["id"] for c in gaps],
    }
    unconfirmed = sum(1 for c in gaps if c["evidence"] == "none")

    tags = []
    if unconfirmed:
        tags.append(f"핵심 미확인 {unconfirmed}개")
    if len(gaps) > unconfirmed:
        tags.append(f"핵심 직접 입력 {len(gaps) - unconfirmed}개")
    if ltv["priorDepositPending"]:
        tags.append("선순위 보증금 불일치" if ltv["priorConflict"] else PRIOR_PENDING_LABEL)
    if ltv["mortgagePending"]:
        tags.append(MORTGAGE_PENDING_LABEL)
    if ltv["deposit10k"] is None:
        tags.append(DEPOSIT_MISSING_LABEL)
    if ltv["ratioPct"] is not None:
        tags.append(f"{RATIO_LABEL} {ltv['ratioText']}")
    for key, label in (("trust", "신탁"), ("seizure", "압류"), ("leaseRegistration", "임차권등기")):
        c = by_id[key]
        tags.append(f"{label} {c['value']}")
    tags.append(f"보증보험 {by_id['guaranteeEligible']['value']}")

    events = sorted(inp.get("history") or [], key=lambda e: e.get("date", ""), reverse=True)
    prop = inp.get("property") or {}
    requests = build_requests(inp, by_id)
    docs = documents(by_id, requests)
    for doc in docs:
        for item in doc["items"]:
            if item["checkId"]:
                by_id[item["checkId"]]["documentIds"].append(doc["id"])
        if doc["request"] and doc["request"]["status"] in {"refused", "noResponse"}:
            by_id["requestRefusals"]["documentIds"].append(doc["id"])
    return {
        "ok": True,
        "key": inp.get("key"),
        "isDemo": bool(inp.get("isDemo")),
        "property": {**prop, "housingLabel": HOUSING_LABELS.get(prop.get("housingType"), "주택")},
        "asOf": today.isoformat(),
        "grade": grade,
        "decision": decision,
        "gradeLabel": GRADE_LABELS[grade],
        "headline": headline,
        "tags": tags,
        "reasons": reasons,
        "coreGaps": [{"id": c["id"], "label": c["label"], "value": c["value"], "evidence": c["evidence"],
                      "evidenceLabel": c["evidenceLabel"]} for c in gaps],
        "ltv": ltv,
        "checks": checks,
        "counts": counts,
        "rights": [c for c in checks if c["area"] == "rights"],
        "requests": requests,
        "stages": build_stages(by_id, ltv),
        "clauses": build_clauses(inp, by_id, ltv),
        "history": events,
        "historySummary": history_summary(events),
        "depositGuide": deposit_guide(inp, ltv),
        "repayment": repayment(inp, ltv),
        "documents": docs,
        "guarantees": guarantees(inp, ltv, by_id),
        "aftercare": aftercare(inp),
        "inspection": inp.get("inspection") or {"status": "none"},
        "notice": "검토한 자료와 입력값에 따른 참고 등급입니다. 보증금 반환이나 보증 가입을 보장하지 않습니다.",
    }


if __name__ == "__main__":
    today = date(2026, 10, 30)
    # 시연 예시: 사용자가 직접 입력한 값만 있는 아파트. 위험 신호는 없지만 핵심 근거가 없어 '확인 필요'다.
    typed = {
        "property": {"housingType": "apartment", "address": "서울 예시구"},
        "deposit10k": 42000,
        "price": {"basis": "market", "value10k": 90000, "official10k": 63000, "source": "input"},
        "registry": {"source": "input", "issuedAt": "2026-10-28", "mortgageMax10k": 12000, "trust": "no",
                     "seizure": "no", "auction": "no", "leaseRegistration": "no", "ownerMatches": "yes",
                     "lastOwnershipChange": "2019-05-02"},
        "landlord": {"taxArrears": "no", "guaranteeEligible": "yes"},
        "building": {"use": "residential", "violation": "no"},
        "market": {"jeonse10k": 41000, "source": "trade"},
    }
    r = evaluate(typed, today)
    assert r["grade"] == "caution" and r["gradeLabel"] == "주의" and r["coreGaps"], r["reasons"]
    assert {c["id"] for c in r["reasons"]} <= {c["id"] for c in r["checks"] if c["core"]}
    # 같은 집을 서버가 확인한 값(실거래 집값, 등기부 근거, 확인한 납세증명서)으로 채우면 '안심'이다.
    clean = {**typed, "price": {**typed["price"], "source": "trade"},
             "registry": {**typed["registry"], "mortgageSource": "registry", "dateSource": "registry",
                          "rightsSource": "registry"},
             "landlord": {**typed["landlord"], "taxSource": "submitted"}}
    r = evaluate(clean, today, confirmed_prior_deposits10k=0)
    assert r["grade"] == "safe" and not r["coreGaps"], r["coreGaps"]
    assert r["ltv"]["ratioPct"] == 60.0 and not r["ltv"]["isLowerBound"]
    assert r["ltv"]["stressRatioPct"] == 66.7  # 5.4억 / (9억 × 0.9)
    assert r["ltv"]["headroom10k"]["80"] == 18000  # 9억 × 80% − 5.4억

    trust = {**clean, "registry": {**clean["registry"], "trust": "yes"}}
    assert evaluate(trust, today)["grade"] == "danger"

    unknown = {**clean, "registry": {**clean["registry"], "mortgageMax10k": None}}
    r = evaluate(unknown, today)
    assert r["grade"] == "caution" and r["ltv"]["isLowerBound"]

    # 입력 검증: 잘못된 값은 ValueError(→ 400), 믿을 수 없는 출처는 낮춘다.
    def rejects(payload) -> bool:
        try:
            validate_input(payload, today)
        except ValueError:
            return True
        return False

    assert rejects([]) and rejects({"property": "x"}) and rejects({"requests": "x"}) and rejects({"history": "x"})
    assert rejects({**clean, "deposit10k": -50000})
    for started in ({k: v for k, v in clean.items() if k != "deposit10k"}, {**clean, "deposit10k": None}):
        held = evaluate(validate_input(started, today), today)
        assert held["ltv"]["ratioPct"] is None and held["ltv"]["stressRatioPct"] is None
    assert rejects({**clean, "deposit10k": 0})
    assert "asOf" not in validate_input({**clean, "asOf": "2019-01-01"}, today)
    assert rejects({**clean, "price": {**clean["price"], "value10k": -1}})
    assert rejects({**clean, "price": {**clean["price"], "value10k": 0}})
    assert rejects({**clean, "registry": {**clean["registry"], "mortgageMax10k": "abc"}})
    assert rejects({**clean, "registry": {**clean["registry"], "issuedAt": "2027-01-01"}})
    assert rejects({**clean, "registry": {**clean["registry"], "lastOwnershipChange": "어제"}})
    assert rejects({**clean, "deposit10k": "nan"}) and rejects({**clean, "deposit10k": "inf"}) and rejects({**clean, "deposit10k": [1]})
    assert rejects({**clean, "price": {**clean["price"], "source": ["trade"]}})
    assert rejects({**clean, "building": {"use": ["residential"]}}) and rejects({**clean, "history": [1]})
    assert not rejects(clean)
    spoofed = validate_input({**clean, "price": {**clean["price"], "source": "inspected"}}, today)
    assert spoofed["price"]["source"] == "input" and evaluate(spoofed, today)["ltv"]["priceSource"] == "input"
    assert validate_input({**clean, "isDemo": True, "price": {**clean["price"], "source": "inspected"}}, today)["price"]["source"] == "input"

    over = {**clean, "deposit10k": 72000}  # (1.2억 + 7.2억) / 9억 = 93.3%
    assert evaluate(over, today)["grade"] == "danger"

    recent = {**clean, "registry": {**clean["registry"], "lastOwnershipChange": "2026-09-15"}}
    assert evaluate(recent, today)["grade"] == "caution"

    refused = {**clean, "requests": {"taxCert": "refused"}}
    r = evaluate(refused, today)
    assert r["grade"] == "caution" and any(q["status"] == "refused" for q in r["requests"])

    villa = {**clean, "property": {"housingType": "villa"}, "deposit10k": 20000,
             "price": {"basis": "official", "official10k": 15000, "source": "input"},
             "registry": {**clean["registry"], "mortgageMax10k": 0}}
    r = evaluate(villa, today, confirmed_prior_deposits10k=0)  # 2억 / (1.5억 × 140%) = 95.2% → 위험, 공시가 126% 초과 → 주의 항목 포함
    assert r["grade"] == "danger" and r["ltv"]["price10k"] == 21000
    assert any(c["id"] == "hug126" and c["result"] == "caution" for c in r["checks"])

    pricey = {**clean, "deposit10k": 47000}  # 시세 4.1억보다 14.6% 비쌈
    assert any(c["id"] == "marketGap" and c["result"] == "caution" for c in evaluate(pricey, today)["checks"])

    multi = {**clean, "property": {"housingType": "multi"}}
    r = evaluate(multi, today)
    assert r["grade"] == "caution" and r["ltv"]["isLowerBound"]
    assert any(q["id"] == "fixedDate" for q in r["requests"])
    print("jeonse_verdict self-check OK")
