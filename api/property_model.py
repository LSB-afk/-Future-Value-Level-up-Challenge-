"""Real-estate detail model for the MoveValue property dashboard.

The model intentionally separates exact public-source fields from prototype
market estimates. Exact apartment/building fields come from the Korea Real Estate
Board complex register; rent/jeonse baselines come from the 2025 Daejeon rental
transaction aggregation; sale/public-price fields are deterministic estimates until the
MOLIT/PublicData keys are connected.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from building_ledger_adapters import ledger_for_market
from jeonse_safeguard import build_safeguard
from real_estate_price_adapters import enrich_market_from_live


ROOT = Path(__file__).resolve().parents[1]
AREAS_PATH = ROOT / "data" / "areas.actual.json"
CURRENT_YEAR = 2026
DEFAULT_DESTINATION = "dunsan"

PUBLIC_SOURCES = [
    {
        "name": "한국부동산원 공동주택 단지 식별정보",
        "url": "https://www.data.go.kr/data/15106861/fileData.do",
        "fields": "단지명, 주소, 세대수, 동수, 사용승인일",
        "status": "실데이터",
    },
    {
        "name": "소상공인시장진흥공단 상가정보 · © OpenStreetMap contributors",
        "url": "https://www.openstreetmap.org/copyright",
        "fields": "단지 좌표(원천에 좌표가 없어 주소로 연결, 일부는 같은 도로 기준 대략 위치)",
        "status": "실데이터 연결",
    },
    {
        "name": "국토교통부 실거래가 공개시스템 대전 전월세 2025 집계",
        "url": "https://rt.molit.go.kr/pt/xls/xls.do?mobileAt=",
        "fields": "인근 권역별 월세·보증금·전세 중앙값과 예시 거래",
        "status": "실데이터 집계",
    },
    {
        "name": "국토교통부 아파트 매매 실거래가 API",
        "url": "https://www.data.go.kr/data/15126468/openapi.do?recommendDataYn=Y",
        "fields": "단지별 매매 실거래가",
        "status": "상세 클릭 시 API 키 기반 live 보정 지원",
    },
    {
        "name": "국토교통부 아파트 전월세 실거래가 API",
        "url": "https://www.data.go.kr/data/15126474/openapi.do",
        "fields": "단지별 전월세 실거래가",
        "status": "상세 클릭 시 API 키 기반 live 보정 지원",
    },
    {
        "name": "VWorld 지오코더/지도 API",
        "url": "https://www.vworld.kr/dev/v4dv_geocoderguide2_s001.do",
        "fields": "주소-좌표 변환, 건물·토지 공간 연계",
        "status": "API 키 연계 예정",
    },
]

_AREA_CACHE: dict | None = None


def number(value, default=0.0) -> float:
    try:
        if value in {"", None}:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def integer(value, default=0) -> int:
    return int(round(number(value, default)))


def clamp(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    return max(minimum, min(maximum, value))


def stable_ratio(key: str, minimum: float, maximum: float) -> float:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    value = int(digest[:10], 16) / float(0xFFFFFFFFFF)
    return minimum + (maximum - minimum) * value


def format_money_10k(value) -> str:
    amount = int(round(number(value)))
    if amount >= 10000:
        eok = amount // 10000
        rest = amount % 10000
        return f"{eok}억 {rest:,}만원" if rest else f"{eok}억원"
    return f"{amount:,}만원"


def parse_money_10k(value) -> float | None:
    """'3억', '8억 5천', '1.8억', '6천만 원', '30000'(만원) → 만원 단위 숫자. 모르면 None.

    작은 모델은 "3억"을 만원 단위로 바꾸다 틀린다. 그래서 사용자가 말한 그대로 받아 여기서 바꾼다.
    """
    # 모호하거나 일부만 읽히는 입력은 None으로 돌려 사용자에게 다시 묻게 한다. 낮게 잘못 읽으면
    # 빚 비율이 낮아져 위험이 작아 보인다 (리뷰 2026-11-08: "2억5000"→2억, "3억~4억"→7억, "-1억"→1억).
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) and value >= 0 else None
    text = str(value).replace(",", "").replace(" ", "")
    # "60,000,000원"처럼 단위 글자 없이 '원'으로 끝나면 원 단위다. 만원으로 읽으면 1만 배가 된다(전체 QA Astra-06).
    won = re.fullmatch(r"(\d+(?:\.\d+)?)원", text)
    if won:
        return float(won.group(1)) / 10000
    text = re.sub(r"원$", "", text)
    if not text or re.search(r"[~\-–]", text):
        return None
    # 단위 없는 큰 숫자(1천만 이상)는 만원 단위로 보면 1,000억이 넘으므로 원 단위로 쓴 것으로 본다.
    # 정수든 소수든 같은 규칙을 쓴다. "10000000"과 "10000000.0"이 1만 배 다르게 읽혔다(재점검 Astra N1).
    if re.fullmatch(r"\d{8,}(\.\d+)?", text):
        return float(text) / 10000
    if re.fullmatch(r"\d+(\.\d+)?만?", text):
        return float(text.rstrip("만"))
    units = {"억": 10000, "천만": 1000, "백만": 100, "십만": 10, "만": 1, "천": 1000, "백": 100, "십": 10}
    total, pos, last_unit = 0.0, 0, ""
    for match in re.finditer(r"(\d+(?:\.\d+)?)(억|천만|백만|십만|만|천|백|십)?", text):
        if match.start() != pos:
            return None
        amount, unit = float(match.group(1)), match.group(2)
        if unit is None:
            # "2억5000"처럼 억 뒤에 단위 없이 붙은 세 자리 이상 숫자는 만원으로 읽는다. "3억5"는 모호해서 묻는다.
            if last_unit != "억" or len(match.group(1)) < 3:
                return None
            unit = "만"
        total += amount * units[unit]
        pos, last_unit = match.end(), unit
    if pos != len(text):
        return None
    return total if pos else None


def topic(value) -> str:
    text = str(value or "아파트")
    last = ord(text[-1])
    has_batchim = 0xAC00 <= last <= 0xD7A3 and (last - 0xAC00) % 28 != 0
    return f"{text}{'은' if has_batchim else '는'}"


def load_areas() -> list[dict]:
    global _AREA_CACHE
    if _AREA_CACHE is None:
        with AREAS_PATH.open(encoding="utf-8") as file:
            _AREA_CACHE = json.load(file)
    return list(_AREA_CACHE.get("areas", []))


def haversine_km(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> float:
    radius = 6371.0088
    phi1 = math.radians(a_lat)
    phi2 = math.radians(b_lat)
    d_phi = math.radians(b_lat - a_lat)
    d_lambda = math.radians(b_lng - a_lng)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return radius * 2 * math.atan2(math.sqrt(h), math.sqrt(1 - h))


def normalized_district(value: str) -> str:
    text = str(value or "").strip()
    return text.removeprefix("대전 ")


def nearest_living_area(apartment: dict) -> dict:
    areas = load_areas()
    if not areas:
        return {}

    apt_district = normalized_district(apartment.get("district", ""))
    candidates = [
        area for area in areas if apt_district and apt_district in normalized_district(area.get("district", ""))
    ] or areas
    apt_lat = number(apartment.get("lat"))
    apt_lng = number(apartment.get("lng"))
    return min(
        candidates,
        key=lambda area: haversine_km(apt_lat, apt_lng, number(area.get("lat")), number(area.get("lng"))),
    )


def price_living_area(apartment: dict) -> dict:
    """주거비 기준 생활권. 추천 순위와 같게 단지의 구·동이 속한 곳을 먼저 쓴다."""
    district = normalized_district(apartment.get("district", ""))
    for area in load_areas():
        evidence = area.get("evidence") or {}
        if evidence.get("rentDistrict") == district and apartment.get("dong") in (evidence.get("rentDongs") or []):
            return area
    return nearest_living_area(apartment)


def building_age(apartment: dict) -> int:
    year = integer(apartment.get("approvalYear"))
    return max(0, CURRENT_YEAR - year) if year else 0


def area_options(apartment: dict, market: dict | None = None) -> list[dict]:
    if market:
        raw_areas = sorted(
            round(number(record.get("exclusiveM2")), 2)
            for record in [
                *market.get("molitTradeRecords", []),
                *market.get("molitRentRecords", []),
            ]
            if number(record.get("exclusiveM2")) > 0
        )
        live_areas: list[float] = []
        for value in raw_areas:
            if not live_areas or abs(value - live_areas[-1]) > 0.2:
                live_areas.append(value)
        if live_areas:
            return [{"exclusiveM2": value, "pyeong": round(value / 3.3058, 1), "sourceMode": "molit_live"} for value in live_areas]

    households = max(1, integer(apartment.get("households"), 1))
    gross_area = number(apartment.get("grossFloorAreaM2"))
    if not gross_area:
        return []  # 연면적이 없으면 면적을 지어내지 않는다.
    base = clamp((gross_area / households) * 0.72, 36, 135)
    options = sorted({round(clamp(base * factor, 18, 165), 1) for factor in (0.82, 1.0, 1.22)})
    return [{"exclusiveM2": value, "pyeong": round(value / 3.3058, 1), "sourceMode": "gross_area_estimate"} for value in options]


def estimate_market(apartment: dict, area: dict) -> dict:
    seed = apartment.get("id") or apartment.get("name") or apartment.get("address") or "property"
    age = building_age(apartment)
    households = max(1, integer(apartment.get("households"), 1))
    # 생활권 중앙값을 그대로 쓴다. 하한이나 기본값으로 바꾸면 보증금이 시세보다 높다는 경고가 가려진다.
    area_jeonse = number(area.get("jeonse10k"))
    area_monthly = number(area.get("rentMonthly10k"))
    area_deposit = number(area.get("deposit10k"))

    scale = stable_ratio(f"{seed}:scale", 0.88, 1.16)
    size_factor = clamp(0.94 + math.log10(max(households, 30)) * 0.045, 0.94, 1.13)
    age_factor = 1.08 if age <= 10 else 1.0 if age <= 25 else 0.93
    parking_factor = 1.03 if integer(apartment.get("parkingCount")) > households else 1.0
    recent_jeonse = area_jeonse * scale * age_factor * 0.98
    recent_sale = max(recent_jeonse / stable_ratio(f"{seed}:ratio", 0.55, 0.72), recent_jeonse * 1.18)
    recent_sale = recent_sale * size_factor * parking_factor
    official_price = recent_sale * stable_ratio(f"{seed}:official", 0.55, 0.69)
    monthly_rent = area_monthly * stable_ratio(f"{seed}:monthly", 0.92, 1.16)
    monthly_deposit = area_deposit * stable_ratio(f"{seed}:deposit", 0.85, 1.3)
    surrounding_sale = area_jeonse / 0.62
    price_change = stable_ratio(f"{seed}:change", -5.8, 8.7)
    volatility = stable_ratio(f"{seed}:volatility", 2.2, 12.5)

    return {
        "recentSale10k": round(recent_sale),
        "recentJeonse10k": round(recent_jeonse),
        "monthlyRent10k": round(monthly_rent),
        "monthlyDeposit10k": round(monthly_deposit),
        "officialPrice10k": round(official_price),
        "surroundingAverageSale10k": round(surrounding_sale),
        "surroundingAverageJeonse10k": round(area_jeonse),
        "saleGapPercent": round(((recent_sale - surrounding_sale) / surrounding_sale) * 100, 1)
        if surrounding_sale
        else 0,
        "jeonseRatio": round((recent_jeonse / recent_sale) * 100, 1) if recent_sale else 0,
        "depositOfficialRatio": round((recent_jeonse / official_price) * 100, 1) if official_price else 0,
        "priceChangeRate": round(price_change, 1),
        "volatilityRate": round(volatility, 1),
        "sourceMode": "public_area_proxy",
        "sourceLabel": "공개 단지정보 + 인근 전월세 실거래 기반 추정",
        "liveStatus": {},
    }


def commute_minutes_for(area: dict, destination: str = DEFAULT_DESTINATION) -> int:
    minutes = area.get("commuteMinutes", {})
    return integer(minutes.get(destination) or minutes.get(DEFAULT_DESTINATION), 45)


def _record_month(record: dict) -> str:
    year = str(record.get("dealYear") or "").strip()
    month = str(record.get("dealMonth") or "").strip()
    if not year or not month:
        return ""
    try:
        return f"{int(year):04d}.{int(month):02d}"
    except ValueError:
        return ""


def _average(values: list[float]) -> int:
    return round(sum(values) / len(values)) if values else 0


def transaction_trend(apartment: dict, market: dict) -> list[dict]:
    grouped: dict[str, dict[str, list[float]]] = {}

    for record in market.get("molitTradeRecordsForTrend") or market.get("molitTradeRecords") or []:
        month = _record_month(record)
        amount = number(record.get("amount10k"))
        if month and amount:
            grouped.setdefault(month, {"sale": [], "jeonse": [], "monthlyRent": []})["sale"].append(amount)

    for record in market.get("molitRentRecordsForTrend") or market.get("molitRentRecords") or []:
        month = _record_month(record)
        deposit = number(record.get("deposit10k"))
        monthly_rent = number(record.get("monthlyRent10k"))
        if not month or not deposit:
            continue
        bucket = grouped.setdefault(month, {"sale": [], "jeonse": [], "monthlyRent": []})
        if monthly_rent:
            bucket["monthlyRent"].append(monthly_rent)
        else:
            bucket["jeonse"].append(deposit)

    rows = []
    for month in sorted(grouped.keys())[-12:]:
        bucket = grouped[month]
        sale_values = bucket.get("sale", [])
        jeonse_values = bucket.get("jeonse", [])
        monthly_values = bucket.get("monthlyRent", [])
        rows.append(
            {
                "month": month,
                "sale10k": _average(sale_values),
                "jeonse10k": _average(jeonse_values),
                "monthlyRent10k": round(sum(monthly_values) / len(monthly_values), 1) if monthly_values else 0,
                "volume": len(sale_values) + len(jeonse_values) + len(monthly_values),
                "saleVolume": len(sale_values),
                "jeonseVolume": len(jeonse_values),
                "monthlyRentVolume": len(monthly_values),
                "sourceMode": "molit_live",
            }
        )
    return rows


def signal_status(value: bool, warning: bool = False) -> str:
    if value:
        return "high"
    if warning:
        return "warning"
    return "ok"


def build_risk(apartment: dict, market: dict) -> dict:
    age = building_age(apartment)
    jeonse_ratio = number(market.get("jeonseRatio"))
    official_ratio = number(market.get("depositOfficialRatio"))
    recent_jeonse = number(market.get("recentJeonse10k"))
    sale_live = bool(market.get("saleLive"))
    jeonse_live = bool(market.get("jeonseLive"))
    live = sale_live and jeonse_live
    sale_label = "실거래" if live else "추정"
    tail = "깡통전세 실무 기준 보증금+대출 80% · HUG 보증 한도 90%"

    # 비교하는 두 값의 출처가 다르면(실거래 vs 추정) 비교하지 않고 '확인 필요'로 둔다.
    # 추정끼리의 비교도 마찬가지다: 추정 공시가격·추정 주변 시세는 단지마다 고정 난수로 만든 값이라
    # '정상'으로 표시하면 근거 없는 안심이 된다 (B008 판정, 2026-11-08 QA).
    if sale_live != jeonse_live:
        ratio_signal = {"value": f"{jeonse_ratio:.1f}%", "status": "unknown",
                        "evidence": f"매매가·전세가 중 하나만 실거래 → 전세가율 비교 불가. 같은 평형 매매 실거래 확인 필요. {tail}"}
    elif live and market.get("areaMatched") is False:
        ratio_signal = {"value": f"{jeonse_ratio:.1f}%", "status": "unknown",
                        "evidence": f"최근 매매·전세 평형 상이 → 전세가율 비교 불가. 같은 평형 매매가 확인 필요. {tail}"}
    elif live and (((market.get("liveStatus") or {}).get("molitTrade") or {}).get("incomplete")
                   or ((market.get("liveStatus") or {}).get("molitRent") or {}).get("incomplete")):
        # 실거래를 다 받지 못한 달이 있으면(1,000건 넘는 달·조회 실패) 중앙값이 치우칠 수 있어 '정상'으로 두지 않는다(재점검 Astra-13).
        ratio_signal = {"value": f"{jeonse_ratio:.1f}%", "status": "unknown" if jeonse_ratio < 80 else "high",
                        "evidence": f"일부 달 실거래 미수신 → 참고값. 같은 평형 실거래 직접 확인 필요. {tail}"}
    elif not live:
        # 추정 시세의 전세가율은 계산 구조상 47~72%에 갇혀 80%에 닿지 않는다(B008 G1). '정상'으로 두면 근거 없는 안심이다.
        ratio_signal = {"value": f"{jeonse_ratio:.1f}% (추정)", "status": "unknown",
                        "evidence": f"추정 매매가 {format_money_10k(market['recentSale10k'])}, 전세가 {format_money_10k(market['recentJeonse10k'])}으로 계산한 참고값 · 판정 제외. 같은 평형 실거래 확인 필요. {tail}"}
    else:
        basis = market.get("jeonseRatioBasis") or (f"전용 {market['areaM2']:.0f}㎡" if market.get("areaM2") else "")
        ratio_signal = {"value": f"{jeonse_ratio:.1f}%", "status": signal_status(jeonse_ratio >= 80, jeonse_ratio >= 70),
                        "evidence": f"실거래 {basis} 기준. {tail} 매매가 부풀림 시 비율이 낮아 보일 수 있음 · '매매가 급등' 항목 병행 확인"}

    # 공시가격 기준은 HUG 반환보증 규칙만 쓴다: 보증금 ≤ 공시가격 × 140% × 90% = 126% (위키 hug-return-guarantee-current-rules).
    # 예전 120%·95% 선은 근거가 없어 지웠다(B010 P7).
    # HUG는 아파트·오피스텔 가격을 KB·부동산원 시세부터 쓰고 공시가격 환산은 그다음이다(위키 hug-housing-value-source-order).
    # 그래서 아파트에는 126% 규칙을 판정에 쓰지 않고 참고로만 보여 준다(B011 리뷰).
    # 오피스텔도 HUG가 시세를 먼저 쓴다(전체 QA Sol P03).
    is_apartment = any(t in str(apartment.get("category") or "아파트") for t in ("아파트", "오피스텔"))
    if market.get("officialPriceLive") and is_apartment:
        official_signal = {"value": f"{official_ratio:.1f}%", "status": "info",
                           "evidence": f"공동주택 공시가격 {format_money_10k(market['officialPrice10k'])} 대비 전세 시세. 아파트는 HUG가 시세 우선 적용 → 공시가격 126% 기준은 참고용."}
    elif market.get("officialPriceLive"):
        # 이 비율에는 선순위채권이 빠져 있다. 넘으면 주의지만, 안 넘어도 '양호'라 할 수 없어 참고로 둔다(재점검 Sol P03).
        over = official_ratio > 126
        official_signal = {"value": f"{official_ratio:.1f}%", "status": "warning" if over else "info",
                           "evidence": f"공시가격 {format_money_10k(market['officialPrice10k'])}(공시가격 API) 대비 전세 시세. "
                                       + ("연립·다세대 등은 HUG가 공시가격 환산액(×140%) 우선 적용 · 보증금과 선순위채권 합계가 공시가격 126% 초과 시 반환보증 가입 어려울 수 있음(최종은 HUG 심사)" if over else "공시가격 126% 이하. 선순위채권이 있으면 그만큼 한도 감소")}
    elif is_apartment:
        official_signal = {"value": "확인 필요", "status": "info",
                           "evidence": "공시가격 API 미연결. 아파트는 HUG가 시세 우선 적용 → 공시가격은 참고용. 부동산공시가격알리미에서 확인 가능"}
    else:
        official_signal = {"value": "확인 필요", "status": "unknown",
                           "evidence": "공시가격 API 미연결 · 비교 제외. 부동산공시가격알리미에서 공시가격 확인 필요. 연립·다세대 등은 HUG가 공시가격 × 140%를 집값으로 보고 그 90%(공시가격의 126%)에서 선순위채권을 뺀 만큼 보증"}

    # 같은 달에 같은 평형 전세 보증금이 매매가 이상인 거래 = 그 시점에 보증금이 집값 이상(정의상 깡통). 동시진행 수법의 흔적일 수 있다.
    overlap = market.get("depositOverSaleMonths") or []
    if not (sale_live and jeonse_live and market.get("areaM2")):
        concurrent_signal = {"value": "확인 필요", "status": "unknown",
                             "evidence": "같은 평형 매매·전세 실거래가 함께 있어야 확인 가능"}
    elif overlap:
        concurrent_signal = {"value": f"{len(overlap)}개월", "status": "warning",
                             "evidence": f"{', '.join(overlap[:4])}에 같은 평형 전세 보증금이 같은 달 매매가 이상. 매매·전세 동시 진행 수법의 흔적 가능성. 동·호 비공개로 같은 호실 여부 확인 불가 → 계약 대상 집의 매매·소유자 변경 계획 확인 필요"}
    else:
        concurrent_signal = {"value": "없음", "status": "ok",
                             "evidence": "최근 12개월 같은 평형 · 같은 달 매매가 이상 전세 보증금 없음"}

    # 아래는 판정 기준선이 확인되지 않은 비교라 '참고(info)'로만 보여 주고 점수에 넣지 않는다(B010: 공개 괴리율 기준 없음).
    references = []
    surge = market.get("saleSurgePct")
    if sale_live and surge is not None:
        references.append({"label": "매매가 급등(참고)", "value": f"{surge:+.1f}%", "status": "info",
                           "evidence": f"{market.get('saleSurgeBasis')}. 매매가 부풀림 시 전세가율이 낮아 보이는 착시 발생. 기준선 없음 · 큰 차이 시 감정가·분양가 근거 확인 필요"})
    district = number(market.get("districtJeonseMedian10k"))
    if jeonse_live and district and recent_jeonse:
        gap = (recent_jeonse - district) / district * 100
        side = ("주변보다 비싼 전세 · 보증금 부풀림 여부 확인 필요" if gap > 0 else "주변보다 싼 전세 · 광고와 실제 매물·조건 일치 여부 확인 필요(미끼 광고 사례)")
        references.append({"label": "주변 전세 중앙값 대비(참고)", "value": f"{gap:+.1f}%", "status": "info",
                           "evidence": f"{market.get('districtJeonseBasis')} {format_money_10k(district)} 대비. {side}. 사기 판별용 공개 기준선 없음"})
    trend = market.get("jeonseTrendPct")
    if jeonse_live and trend is not None:
        references.append({"label": "전세 시세 추이(참고)", "value": f"{trend:+.1f}%", "status": "info",
                           "evidence": f"{market.get('jeonseTrendBasis')}. 전세가 하락 시 만기 때 다음 세입자 보증금만으로 반환이 어려워지는 역전세 부담 증가"})
    references.append({"label": "건축물 노후도(참고)", "value": f"{age}년" if age else "확인 필요", "status": "info",
                       "evidence": f"사용승인일 {apartment.get('approvalDate') or '미제공'} 기준. 노후도는 전세사기 위험 기준 아님"})

    signals = [
        {"label": "매매가 대비 전세가율", **ratio_signal},
        {"label": "공시가격 대비 전세 시세", **official_signal},
        {"label": "같은 달 보증금 ≥ 매매가", **concurrent_signal},
        {
            "label": "등기부 권리관계",
            "value": "미입력",
            "status": "unknown",
            "evidence": "등기부 별도 확인 필요 · 근저당·압류·선순위 임차권",
        },
        *references,
    ]

    score = 12
    weights = {"high": 20, "warning": 11, "unknown": 7, "ok": 0, "info": 0}
    for item in signals:
        score += weights.get(item["status"], 0)
    score = int(clamp(score, 0, 100))
    # 등기부는 늘 미확인이라(자동 수집 없음) 세지 않는다. 나머지 가격 신호 중 모르는 것이 2개 이상이면 '확인 필요'.
    scored_unknown = sum(1 for item in signals if item["status"] == "unknown" and item["label"] != "등기부 권리관계")
    if score >= 70 or any(item["status"] == "high" for item in signals):
        # 깡통 기준(80%)을 넘는 신호가 하나라도 있으면 점수와 상관없이 가장 높은 단계다(리뷰: 점수 상한이 70 미만이 됨).
        level = "계약 전 집중 확인"
        level_key = "high"
    elif score >= 45 or any(item["status"] == "warning" for item in signals):
        level = "주의 요소 있음"
        level_key = "warning"
    elif scored_unknown >= 2 or ratio_signal["status"] == "unknown":
        # 핵심 신호인 전세가율을 모르면 다른 게 괜찮아도 '낮음'이라 하지 않는다.
        # 모르는 가격 신호가 많은데 점수가 낮다고 '낮음'이라 하면 근거 없는 안심이다.
        level = "확인 필요"
        level_key = "unknown"
    else:
        level = "낮음"
        level_key = "low"

    notable = [item for item in signals if item["status"] in {"high", "warning", "unknown"}]
    summary = (
        f"{level}: {notable[0]['label']} 등 {len(notable)}개 항목 계약 전 확인 필요"
        if notable
        else "현재 입력 데이터 기준 큰 위험 신호 낮음"
    )
    return {
        "score": score,
        "level": level,
        "levelKey": level_key,
        "summary": summary,
        "signals": signals,
        "contractChecklist": contract_checklist(apartment, market, signals),
        "disclaimer": "위험 신호 점검은 법적 판정 아님. 등기부등본·건축물대장·임대인 세금 체납 확인 대체 불가.",
    }


def contract_checklist(apartment: dict, market: dict, signals: list[dict]) -> list[dict]:
    age = building_age(apartment)
    high_or_unknown = {item["label"] for item in signals if item["status"] in {"high", "warning", "unknown"}}
    return [
        {
            "label": "등기부등본 선순위 권리",
            "status": "필수 확인",
            "priority": "high",
            "reason": "근저당·압류·가압류·선순위 임차권 자동 수집 불가 → 계약 전 원본 확인 필요",
        },
        {
            "label": "전세보증보험 가능 여부",
            "status": "필수 확인",
            "priority": "high" if "공시가격 대비 전세 시세" in high_or_unknown else "medium",
            "reason": "가입 가능 여부는 보증금·공시가격·선순위 권리 조건에 따라 변동",
        },
        {
            # B010: 판결로 확인된 구조(리베이트 → 분양대금 → 명의 이전)와 업계가 경고하는 신호. 위키 jeonse-fraud-insider-structure.
            "label": "매매·전세 동시진행과 소유자 변경 계획",
            "status": "계약 전 질문",
            "priority": "high" if "같은 달 보증금 ≥ 매매가" in high_or_unknown else "medium",
            "reason": "매매·전세 계약 동시 진행 또는 계약 직후 소유자 변경 시, 보증금이 매매대금·리베이트로 전용되고 변제 능력 없는 명의자에게 이전되는 수법과 유사",
        },
        {
            "label": "분양 담당·등기부 소유자·중개 담당자 역할",
            "status": "계약 전 질문",
            "priority": "medium",
            "reason": "세 사람이 서로 다르고 역할 설명이 없거나, 상담자와 계약서상 중개사가 다르면(무등록·등록증 대여) 계약금 지급 전 확인 필요",
        },
        {
            "label": "임대인 세금 체납 여부",
            "status": "임대인 동의 필요",
            "priority": "high",
            "consent": "landlord",
            "reason": "법정기일이 내 확정일자보다 빠른 세금은 보증금보다 먼저 배당될 수 있음. 계약 전 열람은 임대인 동의 필요(계약 후 보증금 1천만원 초과 임차인은 동의 없이 열람 가능). 거부 시 그 자체를 위험 신호로 간주 · 특약으로 대체",
        },
        {
            "label": "신탁등기 여부",
            "status": "동의 없이 확인",
            "priority": "high",
            "consent": "none",
            "reason": "등기부 갑구에 신탁 기재 시 소유권이 임대인에게 없어 계약 무효 가능",
        },
        {
            "label": "건축물대장 위반건축물 여부",
            "status": "확인 필요",
            "priority": "medium" if age >= 25 else "low",
            "reason": f"사용승인 후 {age}년 경과 단지 · 용도·구조 변경 및 수선 이력 확인 권장",
        },
        {
            "label": "전입신고·확정일자 가능성",
            "status": "계약 전 확인",
            "priority": "high",
            "reason": "대항력·우선변제권 확보를 위해 잔금일·입주일·확정일자 절차 확인 필요",
        },
        {
            "label": "관리비·장기수선충당금",
            "status": "확인 필요",
            "priority": "low",
            "reason": "실거주 비용 판단용 · 최근 관리비, 주차·수선비 부담 구조 확인",
        },
    ]


def lifestyle_summary(area: dict) -> dict:
    soc = area.get("socSummary", {})
    safety = area.get("safetyEnvSummary", {})
    counts = soc.get("counts", {})
    safety_counts = safety.get("counts", {})
    return {
        "livingAreaId": area.get("id", ""),
        "livingAreaName": area.get("name", ""),
        "station": area.get("station", ""),
        "stationDistanceMeters": area.get("stationDistanceMeters"),
        "serviceScore": integer(area.get("serviceScore")),
        "counts": {
            "hospital": integer(counts.get("hospital")),
            "school": integer(counts.get("school")),
            "park": integer(counts.get("park")),
            "police": integer(safety_counts.get("police")),
            "cctv": safety_counts.get("cctv"),  # 대전 자료 미연결이면 None. 0대로 바꾸지 않는다.
        },
        "nearestFacilities": {
            "hospital": soc.get("nearestFacilities", {}).get("hospital"),
            "school": soc.get("nearestFacilities", {}).get("school"),
            "park": soc.get("nearestFacilities", {}).get("park"),
            "police": safety.get("nearestFacilities", {}).get("police"),
        },
    }


def build_property_preview(apartment: dict, destination: str = DEFAULT_DESTINATION) -> dict:
    area = nearest_living_area(apartment)
    market = estimate_market(apartment, price_living_area(apartment))
    risk = build_risk(apartment, market)
    commute_minutes = commute_minutes_for(area, destination)
    return {
        "sale10k": market["recentSale10k"],
        "saleLabel": format_money_10k(market["recentSale10k"]),
        "jeonse10k": market["recentJeonse10k"],
        "monthlyRent10k": market["monthlyRent10k"],
        "monthlyDeposit10k": market["monthlyDeposit10k"],
        "jeonseRatio": market["jeonseRatio"],
        "riskScore": risk["score"],
        "riskLevel": risk["level"],
        "riskLevelKey": risk["levelKey"],
        "commuteMinutes": commute_minutes,
        "commuteLabel": f"{commute_minutes}분",
        "livingAreaName": area.get("name", ""),
        "sourceMode": market["sourceMode"],
    }


def build_property_detail(apartment: dict) -> dict:
    area = nearest_living_area(apartment)
    market = enrich_market_from_live(apartment, estimate_market(apartment, price_living_area(apartment)))
    ledger = ledger_for_market(market)
    trend = transaction_trend(apartment, market)
    risk = build_risk(apartment, market)
    safeguard = build_safeguard(apartment, market)
    lifestyle = lifestyle_summary(area)
    age = building_age(apartment)
    options = area_options(apartment, market)

    return {
        "id": apartment.get("id"),
        "name": apartment.get("name"),
        "prototype": bool(apartment.get("prototype")),
        "address": apartment.get("address"),
        "district": apartment.get("district"),
        "dong": apartment.get("dong"),
        "lat": apartment.get("lat"),
        "lng": apartment.get("lng"),
        "coordinatePrecision": apartment.get("coordinatePrecision"),
        "buildingType": apartment.get("category") or "공동주택",
        "housingType": apartment.get("housingType") or "확인 필요",
        "landUse": "주거지역(정밀 용도지역은 VWorld/토지이음 API 연계 예정)",
        "approvalDate": apartment.get("approvalDate"),
        "approvalYear": integer(apartment.get("approvalYear")),
        "buildingAge": age,
        "households": integer(apartment.get("households")),
        "buildingCount": integer(apartment.get("buildingCount")),
        "parkingCount": integer(apartment.get("parkingCount")) or None,
        "grossFloorAreaM2": number(apartment.get("grossFloorAreaM2")) or None,
        "areaOptions": options,
        "management": {
            "heating": apartment.get("heating") or "확인 필요",
            "method": apartment.get("managementMethod") or "확인 필요",
        },
        "price": market,
        "buildingLedger": ledger,
        "transactions": trend,
        "risk": risk,
        "safeguard": safeguard,
        "lifestyle": lifestyle,
        "socRadius": {"meters": 1600, "lat": apartment.get("lat"), "lng": apartment.get("lng")},
        "dataStatus": {
            "buildingInfo": "실데이터: 한국부동산원 공동주택 단지 식별정보(주차·난방·관리방식 미제공)",
            "rentalMarket": "실데이터 집계: 대전 2025년 인근 전월세 거래 중앙값",
            "salePrice": "실거래 API 키·단지명/주소 매칭 성공 시 live 보정, 실패 시 정보 없음",
            "officialPrice": "추정: 공동주택 공시가격 API는 PNU/공시가격 식별자 매핑 후 live 보정",
            "landUse": "연계 예정: VWorld/토지이음 용도지역 데이터",
        },
        "sources": PUBLIC_SOURCES,
        "limitations": [
            "매매·전월세 live API 키 없음 또는 단지명/주소 매칭 기록 없음 → 정보 없음 표시",
            "전세 위험 신호는 법적 판정 아님 · 계약 전 확인 항목 선별용 체크리스트",
            "별도 서류 확인 필요 · 등기부 권리관계, 세금 체납, 보증보험 가입 가능 여부",
        ],
    }


def property_agent_answer(question: str, detail: dict, candidates: list[dict]) -> dict:
    text = str(question or "").strip()
    price = detail["price"]
    risk = detail["risk"]
    lifestyle = detail["lifestyle"]
    basis_groups = {
        "가격 근거": [
            f"최근 매매가 {format_money_10k(price['recentSale10k'])}",
            f"최근 전세가 {format_money_10k(price['recentJeonse10k'])}",
            f"전세가율 {price['jeonseRatio']}%",
            f"공시가격 대비 보증금 비율 {price['depositOfficialRatio']}%",
        ],
        "통근 근거": [
            f"{lifestyle['livingAreaName']} 인근 기준 주요 목적지 통근시간은 추천 엔진의 경로 API 또는 직선거리 추정값",
            f"가장 가까운 역 {lifestyle['station']}(생활권 중심에서 직선 {number(lifestyle['stationDistanceMeters']) / 1000:.1f}km) · 버스 자료 미연결",
        ],
        "위험 근거": [
            f"{item['label']} {item['value']} · {item['evidence']}"
            for item in risk["signals"]
            if item["status"] in {"high", "warning", "unknown"}
        ][:4],
        "주변 입지 근거": [
            f"생활 SOC {lifestyle['serviceScore']}점",
            f"병원 {lifestyle['counts']['hospital']}개·학교 {lifestyle['counts']['school']}개·공원 {lifestyle['counts']['park']}개",
            f"치안시설 {lifestyle['counts']['police']}개·CCTV " + ("자료 없음" if lifestyle["counts"]["cctv"] is None else f"{lifestyle['counts']['cctv']}대"),
        ],
        "확인 필요 서류": [
            f"{item['label']}: {item['status']}"
            for item in risk.get("contractChecklist", [])
            if item.get("priority") in {"high", "medium"}
        ][:5],
    }
    base_basis = [item for values in basis_groups.values() for item in values[:2]]

    safer = sorted(
        [
            item
            for item in candidates
            if item.get("id") != detail["id"] and item.get("preview", {}).get("riskScore", 100) < risk["score"]
        ],
        key=lambda item: (item["preview"]["riskScore"], abs(item["preview"]["sale10k"] - price["recentSale10k"])),
    )[:3]

    safeguard = detail.get("safeguard") or {}
    gaptong = safeguard.get("gaptong") or {}
    timeline = safeguard.get("timeline") or {}
    center = safeguard.get("center") or {}

    if any(token in text for token in ["비슷", "더 안전", "대안", "찾아"]):
        if safer:
            names = ", ".join(f"{item['name']}({item['preview']['riskLevel']})" for item in safer)
            answer = f"현재 스냅샷 기준 더 낮은 위험 점수 후보 · {names}. 비교표 추가 후 전세가율·입지 점수 병행 확인"
        else:
            answer = "비교한 단지 중 더 낮은 위험 점수 후보 없음"
    elif any(token in text for token in ["깡통", "근저당", "담보", "빚"]):
        answer = (
            f"{topic(detail['name'])} 깡통전세 실무 기준({gaptong.get('thresholdPct', 80)}%) 대비 "
            f"'{gaptong.get('verdictLabel', '판정 불가')}'. "
            f"{gaptong.get('detail', '')} "
            "등기부 을구 채권최고액을 이 금액과 비교하면 판단 가능"
        )
    elif any(token in text for token in ["서류", "특약", "확인해야", "체크", "등기", "준비"]):
        clauses = ", ".join(item.get("title", "") for item in timeline.get("clauses", []))
        answer = (
            "계약 전 등기부등본 갑구(소유자·신탁·압류)·을구(근저당) 확인, 잔금 직전 재열람. "
            f"이 단지 화면에서 {clauses} 문구 바로 복사 가능. "
            "임대인 세금 체납은 동의 필요 · 거부 시 특약으로 대체"
        )
    elif any(token in text for token in ["상담", "센터", "컨설팅", "도움"]):
        answer = (
            f"가장 가까운 곳 · {center.get('name', '전세피해 및 예방지원센터')}(약 {center.get('distanceKm', '-')}km). "
            f"운영 {center.get('days', '')} {center.get('hours', '')}, 전화 {center.get('phone', '')}. "
            "공인중개사가 등기부등본·건축물대장 함께 검토 · 예비 임차인도 계약 전 이용 가능"
        )
    elif any(token in text for token in ["전세", "괜찮", "안전", "사기"]):
        answer = (
            f"{detail['name']} 전세 '{risk['level']}' 단계. "
            f"전세가율 {price['jeonseRatio']}%, 공시가격 대비 보증금 비율 {price['depositOfficialRatio']}% 핵심 근거. "
            "계약 전 등기부등본 선순위 권리·보증보험 가능 여부·임대인 체납 여부 확인 필수"
        )
    elif any(token in text for token in ["왜", "추천", "장점"]):
        answer = (
            f"{topic(detail['name'])} {lifestyle['livingAreaName']} 인근 기준으로 {lifestyle['station']}까지 직선 {number(lifestyle['stationDistanceMeters']) / 1000:.1f}km, "
            f"생활 SOC {lifestyle['serviceScore']}점. "
            f"매매 추정가 주변 평균 대비 {price['saleGapPercent']:+.1f}%, "
            f"전세 위험 신호 {risk['level']}"
        )
    else:
        answer = (
            f"{topic(detail['name'])} 가격·입지·위험 신호 종합 {risk['level']} 단계. "
            "질문 구체화 시 답변 정확도 향상 · 전세 안전성 / 추천 이유 / 비슷한 가격대 대안 중 선택"
        )

    return {
        "answer": answer,
        "basis": base_basis,
        "basisGroups": basis_groups,
        # 규칙 기반 엔진이 실제로 답할 수 있는 갈래만 후속 질문으로 제안한다.
        "followUps": [
            "전세 들어가도 괜찮아?",
            "깡통주택이야?",
            "계약 전에 뭘 확인해야 해?",
            "왜 추천한 거야?",
            "비슷한 가격대에 더 안전한 곳 있어?",
            "가까운 상담 센터 알려줘",
        ],
        "suggestedComparisons": [
            {
                "id": item["id"],
                "name": item["name"],
                "saleLabel": format_money_10k(item["preview"]["sale10k"]),
                "riskLevel": item["preview"]["riskLevel"],
            }
            for item in safer
        ],
        "disclaimer": risk["disclaimer"],
    }
