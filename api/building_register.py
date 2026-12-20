"""Look up the MOLIT 건축HUB building title data for a report address."""
import re
import unicodedata
from datetime import datetime, timezone

import request_guard
from document_requests import DocumentRequestError
from real_estate_price_adapters import ADDRESS_BUDGET_SPENT, KAKAO_KEY_ENVS, env_key, pnu_from_address, request_xml
from registry_lookup import _address_key, _units

ENDPOINT = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
SOURCE = "국토교통부 건축HUB · 건축물대장 표제부"
LOT_ADDRESS = re.compile(r"^(.+?(?:로|길|동|리|가|읍|면)\s+(?:산\s*)?\d+(?:-\d+)?)(?=$|[\s,(])")
KEY_NAMES = ("BUILDING_HUB_API_KEY", "MOLIT_SERVICE_KEY", "PUBLIC_DATA_API_KEY")


def _without_lot_suffix(address):
    return re.sub(r"(?<=\d)번지(?=$|[\s,(])", "", address)


def building_status():
    available = bool(env_key(*KEY_NAMES) and env_key(*KAKAO_KEY_ENVS))
    return {"available": available, "source": SOURCE, "reason": "" if available else
            "건축HUB 주소 조회 미연결. 보유 건축물대장 PDF 대조 가능"}


def lookup_building(address):
    if not isinstance(address, str) or len(address) > 220:
        raise DocumentRequestError(400, "점검 주소 확인 필요")
    address = _without_lot_suffix(" ".join(unicodedata.normalize("NFKC", address).split()))
    match = LOT_ADDRESS.match(address)
    target = _address_key(address)
    if not match or not target:
        raise DocumentRequestError(400, "시·군·구, 도로명·건물번호 또는 지번 포함 필요")
    status = building_status()
    if not status["available"]:
        raise DocumentRequestError(503, status["reason"])
    # A building-title query only needs the base address. Unit and floor are not sent to geocoding.
    pnu, error = pnu_from_address(match.group(1))
    if error == ADDRESS_BUDGET_SPENT:
        raise DocumentRequestError(503, f"{error} · 보유 건축물대장 PDF 대조 가능")
    if not re.fullmatch(r"\d{10}[12]\d{8}", pnu):
        raise DocumentRequestError(422, "정확한 지번 조회 실패 · 점검 대상 도로명주소 또는 지번 확인 필요")
    lot = {"sigunguCd": pnu[:5], "bjdongCd": pnu[5:10], "platGbCd": "1" if pnu[10] == "2" else "0",
           "bun": pnu[11:15], "ji": pnu[15:]}
    if request_guard.within_daily_budget("building", request_guard.BUILDING_DAILY_CALLS):
        raise DocumentRequestError(503, "오늘 건축물대장 조회 한도 소진 · 보유 건축물대장 PDF 대조 가능")
    try:
        root = request_xml(ENDPOINT, {**lot, "serviceKey": env_key(*KEY_NAMES), "numOfRows": "200", "pageNo": "1"})
        code = (root.findtext(".//header/resultCode") or "").strip()
        if code not in {"00", "000", "0000"} or root.find(".//body") is None:
            raise ValueError("provider response")
        count = int(root.findtext(".//body/totalCount") or "0")
    except Exception:
        raise DocumentRequestError(502, "건축HUB 표제부 조회 실패 · 잠시 후 재시도") from None
    if count > 200:
        raise DocumentRequestError(422, "이 지번의 표제부 다수 → 범위 확인 불가. 해당 동 대장 PDF 대조 필요")

    blocks = _units(address)["동"]
    records = []
    for item in root.findall(".//body/items/item"):
        def field(name):
            return (item.findtext(name) or "").strip()

        road, land = field("newPlatPlc"), field("platPlc")
        if target not in {_address_key(road), _address_key(_without_lot_suffix(land))}:
            continue
        if any(field(name) and field(name).zfill(len(expected)) != expected for name, expected in lot.items()):
            continue
        dong = field("dongNm")
        if blocks and _units(" " + (dong if dong.endswith("동") else dong + "동"))["동"] != blocks:
            continue
        date_text = field("useAprDay")
        try:
            approved_at = datetime.strptime(date_text, "%Y%m%d").date().isoformat()
        except ValueError:
            approved_at = None
        records.append({"address": road or land, "buildingName": field("bldNm"), "dongName": dong,
                        "mainUse": field("mainPurpsCdNm"), "approvedAt": approved_at,
                        "aboveGroundFloors": field("grndFlrCnt")})
    return {"records": records, "checkedAt": datetime.now(timezone.utc).isoformat(), "source": SOURCE}
