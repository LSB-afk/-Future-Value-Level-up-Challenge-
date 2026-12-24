#!/usr/bin/env python3
"""Build the Daejeon living-area dataset from real public-data snapshots. No API key needed.

Run scripts/build_apartment_snapshot.py first: each area is centred on its complexes.
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from build_apartment_snapshot import OUTPUT_PATH as APARTMENTS_PATH, Locator, meters, store_rows
from movevalue_adapters import (adapter_source_meta, build_commute_minutes, build_safety_env_metrics, build_soc_metrics,
                                load_facilities)
from public_files import CITY, RENT_KINDS, RENT_YEAR, osm, position, rent_rows


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "areas.actual.json"
RENT_URL = "https://rt.molit.go.kr/pt/xls/xls.do?mobileAt="

# (id, 이름, 구, 법정동). 아파트가 있는 모든 법정동이 정확히 한 생활권에 속한다.
AREA_DEFINITIONS = [
    ("dunsan", "둔산", "서구", "둔산동"),
    ("tanbang", "탄방·용문", "서구", "탄방동 용문동"),
    ("wolpyeong", "월평", "서구", "월평동"),
    ("mannyeon", "만년", "서구", "만년동"),
    ("galma", "갈마", "서구", "갈마동"),
    ("goejeong", "괴정·내동", "서구", "괴정동 가장동 내동"),
    ("doma", "도마·변동", "서구", "도마동 변동"),
    ("boksu", "복수·정림", "서구", "복수동 정림동"),
    ("gwanjeo", "관저·가수원", "서구", "관저동 가수원동"),
    ("doan", "도안", "서구", "도안동"),
    ("yuseong", "봉명·유성온천", "유성구", "봉명동"),
    ("guam", "구암·장대", "유성구", "구암동 장대동"),
    ("gungdong", "궁동·어은", "유성구", "궁동 어은동"),
    ("jukdong", "죽동", "유성구", "죽동"),
    ("noeun", "노은·지족", "유성구", "노은동 지족동"),
    ("banseok", "반석·하기", "유성구", "반석동 하기동"),
    ("sinseong", "신성", "유성구", "신성동"),
    ("doryong", "도룡", "유성구", "도룡동 가정동"),
    ("jeonmin", "전민·문지", "유성구", "전민동 문지동"),
    ("gwanpyeong", "관평", "유성구", "관평동"),
    ("yongsan", "용산", "유성구", "용산동"),
    ("songgang", "송강·봉산", "유성구", "송강동 봉산동"),
    ("dungok", "둔곡", "유성구", "둔곡동"),
    ("sangdae", "상대·원신흥", "유성구", "상대동 원신흥동"),
    ("hakha", "학하·덕명", "유성구", "학하동 덕명동 계산동"),
    ("jinjam", "진잠·대정", "유성구", "원내동 교촌동 대정동 용계동"),
    ("seonhwa", "선화·은행", "중구", "선화동 은행동"),
    ("daeheung", "대흥·대사", "중구", "대흥동 대사동"),
    ("mokdong", "목동·중촌", "중구", "목동 중촌동"),
    ("yongdu", "용두·오류", "중구", "용두동 오류동"),
    ("munhwa", "문화", "중구", "문화동"),
    ("taepyeong", "태평·유천", "중구", "태평동 유천동"),
    ("sanseong", "산성·사정", "중구", "산성동 사정동 안영동"),
    ("busa", "부사·석교", "중구", "부사동 문창동 석교동 호동"),
    ("okgye", "옥계", "중구", "옥계동"),
    ("daejeonstation", "대전역·삼성", "동구", "삼성동 원동 중동 정동 소제동 신안동"),
    ("yongjeon", "용전·홍도", "동구", "용전동 홍도동"),
    ("gayang", "가양·성남", "동구", "가양동 성남동"),
    ("daedong", "대동·자양", "동구", "대동 자양동"),
    ("yongun", "용운", "동구", "용운동"),
    ("panam", "판암", "동구", "판암동"),
    ("sinheung", "신흥·천동", "동구", "신흥동 천동 인동 효동"),
    ("gao", "가오·대성", "동구", "가오동 대성동"),
    ("nangwol", "낭월", "동구", "낭월동"),
    ("ojeong", "오정·대화", "대덕구", "오정동 대화동"),
    ("jungni", "중리·법동", "대덕구", "중리동 법동"),
    ("songchon", "송촌·비래", "대덕구", "송촌동 비래동"),
    ("hoedeok", "회덕", "대덕구", "읍내동 와동 연축동 신대동"),
    ("sintanjin", "신탄진·석봉", "대덕구", "신탄진동 석봉동 덕암동 평촌동 상서동"),
    ("moksang", "목상", "대덕구", "목상동 신일동"),
]


def to_float(value: str) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def median(values: list[float]) -> float:
    if not values:
        raise ValueError("중앙값을 낼 거래가 없는 생활권이 있습니다. 0만원으로 저장하지 않게 멈춥니다.")
    return round(statistics.median(values), 1)


def contract_month(value: str) -> str:
    text = str(value or "").strip()
    if len(text) >= 6 and text[:6].isdigit():
        return f"{text[:4]}.{text[4:6]}"
    return text


def compact_rent_example(row: dict, kind: str, *, dong: str, area: float, deposit: float, monthly: float) -> dict:
    return {
        "contractMonth": contract_month(row.get("계약년월", "")),
        "dong": dong,
        "rentType": row.get("전월세구분") or "",
        "areaM2": round(area, 1),
        "deposit10k": round(deposit),
        "monthlyRent10k": round(monthly),
        "buildingUse": kind,
        "floor": row.get("층") or "",
    }


def build_rent_index() -> dict[tuple[str, str], dict]:
    """(구, 법정동)별 15~85㎡ 거래. 단독다가구는 전용면적 대신 계약면적만 공개된다."""
    index: dict[tuple[str, str], dict] = {}
    for code, kind in RENT_KINDS.items():
        for row in rent_rows(code):
            _, district, dong = row["시군구"].split()[:3]
            area = to_float(row.get("전용면적(㎡)") or row.get("계약면적(㎡)"))
            deposit = to_float(row["보증금(만원)"])
            monthly = to_float(row["월세금(만원)"])
            if area is None or deposit is None or monthly is None or not 15 <= area <= 85:
                continue
            target = index.setdefault((district, dong), {"monthly": [], "deposit": [], "jeonse": [], "examples": [], "count": 0})
            target["count"] += 1
            # 보증금이 월세 240개월치를 넘으면 준전세다(한국부동산원 구분). 월세 중앙값에 섞으면 용산동이 월 11만원으로 보인다.
            if row["전월세구분"] == "월세" and monthly > 0 and deposit <= 240 * monthly:
                target["monthly"].append(monthly)
                target["deposit"].append(deposit)
            elif row["전월세구분"] == "전세" and deposit > 0:
                target["jeonse"].append(deposit)
            else:
                continue  # 중앙값에서 뺀 거래는 예시로도 보여주지 않는다.
            target["examples"].append(compact_rent_example(row, kind, dong=dong, area=area, deposit=deposit, monthly=monthly))
    return index


def select_rent_examples(rows: list[dict], rent_monthly: float, jeonse: float, limit: int = 4) -> list[dict]:
    examples = [example for data in rows for example in data.get("examples", [])]
    if not examples:
        return []

    monthly_examples = [
        item for item in examples if item.get("rentType") == "월세" and float(item.get("monthlyRent10k") or 0) > 0
    ]
    jeonse_examples = [
        item for item in examples if item.get("rentType") == "전세" and float(item.get("deposit10k") or 0) > 0
    ]

    monthly_examples.sort(key=lambda item: (abs(float(item["monthlyRent10k"]) - rent_monthly), item.get("contractMonth", "")))
    jeonse_examples.sort(key=lambda item: (abs(float(item["deposit10k"]) - jeonse), item.get("contractMonth", "")))

    selected = monthly_examples[:3] + jeonse_examples[:1]
    if len(selected) < limit:
        fallback = sorted(
            examples,
            key=lambda item: (
                0 if item.get("rentType") == "월세" else 1,
                abs(float(item.get("monthlyRent10k") or 0) - rent_monthly),
                item.get("contractMonth", ""),
            ),
        )
        selected.extend(fallback)

    unique = []
    seen = set()
    for item in selected:
        key = (
            item.get("contractMonth"),
            item.get("dong"),
            item.get("rentType"),
            item.get("areaM2"),
            item.get("deposit10k"),
            item.get("monthlyRent10k"),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
        if len(unique) >= limit:
            break
    return unique


def rail_stations(stores: list[dict]) -> list[dict]:
    """대전 도시철도·철도역 좌표. 구·동은 가까운 상가 30곳에서 가장 많은 법정동으로 적는다."""
    points = [((float(row["위도"]), float(row["경도"])), f"{CITY} {row['시군구명']} {row['법정동명']}") for row in stores]
    stations = {}
    for item in osm("osm-places.json"):
        tags = item["tags"]
        if tags.get("railway") != "station":
            continue
        name = tags["name"] if tags["name"].endswith("역") else tags["name"] + "역"
        point = position(item)
        nearby = sorted(points, key=lambda entry: meters(entry[0], point))[:30]
        address = statistics.mode(entry[1] for entry in nearby)
        stations.setdefault(name, {"name": name, "address": address, "lat": round(point[0], 6), "lng": round(point[1], 6)})
    return sorted(stations.values(), key=lambda item: item["name"])


def build_dataset() -> tuple[list[dict], list[dict]]:
    rent_index = build_rent_index()
    stores = store_rows()
    facilities = load_facilities(stores, Locator(stores))
    stations = rail_stations(stores)
    homes: dict[tuple[str, str], list[dict]] = {}
    for home in json.loads(APARTMENTS_PATH.read_text(encoding="utf-8"))["apartments"]:
        homes.setdefault((home["district"], home["dong"]), []).append(home)
    covered = [(district, dong) for _, _, district, dongs in AREA_DEFINITIONS for dong in dongs.split()]
    if len(covered) != len(set(covered)) or set(homes) - set(covered):
        raise ValueError(f"생활권에 없거나 겹치는 법정동: {set(homes) - set(covered)}")

    areas = []
    for area_id, name, district, dongs in AREA_DEFINITIONS:
        dongs = dongs.split()
        # 넓은 동에서 작은 단지가 몰린 쪽으로 치우치지 않게, 사람이 사는 곳(세대수)으로 가중한 중심을 쓴다.
        members = [home for dong in dongs for home in homes.get((district, dong), ())]
        weights = [max(1, home["households"]) for home in members]
        lat, lng = (statistics.fmean((home[key] for home in members), weights) for key in ("lat", "lng"))
        area_def = {"lat": lat, "lng": lng}
        rows = [rent_index[(district, dong)] for dong in dongs if (district, dong) in rent_index]
        rent_monthly = median([value for data in rows for value in data["monthly"]])
        jeonse = median([value for data in rows for value in data["jeonse"]])
        station = min(stations, key=lambda item: meters((item["lat"], item["lng"]), (lat, lng)))
        station_distance = round(meters((station["lat"], station["lng"]), (lat, lng)))
        commute_minutes, commute_evidence = build_commute_minutes(area_def)
        soc = build_soc_metrics(area_def, facilities)
        safety_env = build_safety_env_metrics(area_def, soc, facilities)
        rent_examples = select_rent_examples(rows, rent_monthly, jeonse)
        areas.append(
            {
                "id": area_id,
                "name": name,
                "district": f"대전 {district}",
                "address": f"{CITY} {district} {dongs[0]}",
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "station": station["name"],
                "stationDistanceMeters": station_distance,
                "rentMonthly10k": rent_monthly,
                "deposit10k": median([value for data in rows for value in data["deposit"]]),
                "jeonse10k": jeonse,
                "serviceScore": soc["score"],
                "commuteMinutes": commute_minutes,
                "socSummary": {key: soc[key] for key in ("radiusMeters", "counts", "nearestFacilities", "facilityRecords", "sampleFacilities")},
                "safetyEnvSummary": {key: value for key, value in safety_env.items() if key not in {"source", "mode"}},
                "rentExamples": rent_examples,
                "evidence": {
                    "rentSource": f"국토교통부 실거래가 공개시스템 전월세 {RENT_YEAR}년",
                    "rentDistrict": district,
                    "rentDongs": dongs,
                    "matchedRentRecords": sum(int(data["count"]) for data in rows),
                    "rentExampleCount": len(rent_examples),
                    "rentExamplePrivacy": "공개 전월세 파일에서 지번·건물명·도로명은 빼고 계약월·법정동·면적·보증금·월세·주택유형만 표시",
                    "rentFallbackUsed": False,
                    "centerSource": "생활권 법정동에 있는 아파트 단지 좌표의 세대수 가중 평균",
                    "commuteSource": commute_evidence["commuteSource"],
                    "commuteMode": commute_evidence["commuteMode"],
                    "commuteProvider": commute_evidence["commuteProvider"],
                    "commuteFallbackUsed": commute_evidence["fallbackUsed"],
                    "commuteFallbackDestinations": commute_evidence["fallbackDestinations"],
                    "commuteApiKeyEnv": commute_evidence["apiKeyEnv"],
                    "commuteErrors": commute_evidence["errors"],
                    "socSource": soc["source"],
                    "socMode": soc["mode"],
                    "socRadiusMeters": soc["radiusMeters"],
                    "socCounts": soc["counts"],
                    "safetyEnvSource": safety_env["source"],
                    "safetyEnvMode": safety_env["mode"],
                    "safetyEnvRadiusMeters": safety_env["radiusMeters"],
                    "safetyEnvCounts": safety_env["counts"],
                },
            }
        )
    return areas, stations


def main() -> None:
    areas, stations = build_dataset()
    payload = {
        "meta": {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "scope": f"대전광역시 5개 구 {len(areas)}개 생활권",
            "housingSource": {"name": "국토교통부 실거래가 공개시스템 전월세", "year": RENT_YEAR, "url": RENT_URL},
            "stationSource": {"name": "© OpenStreetMap contributors (ODbL)", "url": "https://www.openstreetmap.org/copyright"},
            **adapter_source_meta(),
            "note": (f"주거비는 {RENT_YEAR}년 대전 전월세 신고 자료에서 아파트·연립다세대·단독다가구·오피스텔의 15~85㎡ 거래를 생활권 법정동별로 "
                     "모은 중앙값입니다. 공공임대 거래도 포함되고, 보증금이 월세 240개월치를 넘는 준전세는 월세 중앙값에서 뺐습니다. 통근시간은 경로 API 키가 없으면 직선거리 추정값입니다. "
                     "생활시설은 병원급 의료기관, 초·중·고, 공원 좌표를 반경으로 집계했습니다. CCTV와 대기질은 대전 자료를 연결하지 않아 비워 둡니다."),
        },
        "areas": areas,
        "stations": stations,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.name} ({len(areas)} areas, {len(stations)} stations, "
          f"{sum(area['evidence']['matchedRentRecords'] for area in areas):,} rent records)")


if __name__ == "__main__":
    main()
