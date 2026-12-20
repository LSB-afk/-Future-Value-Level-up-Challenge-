"""Apartment complex data adapter for the MoveValue map layer."""

from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
import urllib.request

import request_guard
from env_loader import load_dotenv
from property_model import build_property_preview


ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "data" / "apartments.seoul.snapshot.json"
AREAS_PATH = ROOT / "data" / "areas.actual.json"
FIXES_PATH = ROOT / "data" / "apartment-coordinate-fixes.json"
API_NAME = "OpenAptInfo"
API_URL = "http://openapi.seoul.go.kr:8088/{key}/json/OpenAptInfo/{start}/{end}/"
API_KEY_ENVS = ("SEOUL_OPEN_API_KEY", "SEOUL_API_KEY", "MOVEVALUE_SEOUL_OPEN_API_KEY")
SOURCE_META = {
    "name": "서울시 공동주택 아파트 정보",
    "url": "https://data.seoul.go.kr/dataList/OA-15818/S/1/datasetView.do",
    "apiName": API_NAME,
    "endpoint": "http://openapi.seoul.go.kr:8088/{KEY}/json/OpenAptInfo/{START_INDEX}/{END_INDEX}/",
}

_CACHE: dict = {}  # API 키별 실시간 데이터, 스냅샷, 다음 재시도 시각(retry_at)
_LIVE_LOCK = threading.Lock()
LIVE_RETRY_SECONDS = 300

load_dotenv()


def seoul_open_api_key() -> str:
    for name in API_KEY_ENVS:
        value = os.getenv(name, "").strip()
        if value and value != "sample":
            return value
    return ""


def apartment_credential_status() -> dict:
    return {"seoulOpenApi": bool(seoul_open_api_key())}


def number(value, default=0):
    try:
        if value in {"", None}:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def integer(value, default=0):
    return int(round(number(value, default)))


def clean_date(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.split(" ")[0]


def normalize_row(row: dict) -> dict | None:
    lat = number(row.get("YCRD"))
    lng = number(row.get("XCRD"))
    if not lat or not lng:
        return None

    approval_date = clean_date(row.get("USE_APRV_YMD"))
    approval_year = integer(approval_date[:4], 0) if approval_date[:4].isdigit() else 0
    address = row.get("APT_RDN_ADDR") or " ".join(
        part for part in [row.get("CTPV_ADDR"), row.get("SGG_ADDR"), row.get("EMD_ADDR"), row.get("DADDR")] if part
    )
    return {
        "id": str(row.get("APT_CD") or row.get("EPIS_MNG_NO") or row.get("SN")),
        "name": str(row.get("APT_NM") or row.get("DADDR") or "이름 미상").strip(),
        "category": str(row.get("CMPX_CLSF") or "공동주택").strip(),
        "address": address.strip(),
        "district": str(row.get("SGG_ADDR") or "").strip(),
        "dong": str(row.get("EMD_ADDR") or "").strip(),
        "lat": round(lat, 7),
        "lng": round(lng, 7),
        "households": integer(row.get("TNOHSH")),
        "buildingCount": integer(row.get("WHOL_DONG_CNT")),
        "approvalDate": approval_date,
        "approvalYear": approval_year,
        "housingType": str(row.get("HH_TYPE") or "").strip(),
        "heating": str(row.get("MN_MTHD") or "").strip(),
        "managementMethod": str(row.get("MNG_MTHD") or "").strip(),
        "parkingCount": integer(row.get("PRK_CNTOM")),
        "grossFloorAreaM2": round(number(row.get("GFA")), 2),
        "sourceUpdatedAt": clean_date(row.get("MDFCN_YMD")),
    }


def fetch_page(key: str, start: int, end: int) -> dict:
    url = API_URL.format(key=key, start=start, end=end)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=20) as response:  # noqa: S310 - official public API endpoint.
            return json.loads(response.read().decode("utf-8"))
    except (URLError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"서울 공동주택 API 호출 실패: {exc}") from exc


def fetch_live_dataset(key: str) -> dict:
    page_size = 1000
    first = fetch_page(key, 1, 1)
    root = first.get(API_NAME, {})
    total = int(root.get("list_total_count") or 0)
    if total <= 0:
        raise RuntimeError("서울 공동주택 API 응답에 총 건수가 없습니다.")

    apartments: list[dict] = []
    for start in range(1, total + 1, page_size):
        end = min(start + page_size - 1, total)
        payload = fetch_page(key, start, end)
        rows = payload.get(API_NAME, {}).get("row", [])
        apartments.extend(item for row in rows if (item := normalize_row(row)))
    apartments.sort(key=lambda item: (item["district"], item["dong"], item["name"]))
    return {
        "meta": {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "source": SOURCE_META,
            "totalRecords": total,
            "recordsWithCoordinates": len(apartments),
            "complete": True,
            "coordinateFields": {"lat": "YCRD", "lng": "XCRD"},
            "note": "서울 열린데이터광장 OpenAptInfo live API 정규화 공동주택 단지 데이터",
        },
        "apartments": apartments,
    }


def load_snapshot() -> dict:
    with SNAPSHOT_PATH.open(encoding="utf-8") as file:
        dataset = json.load(file)

    if dataset.get("meta", {}).get("complete"):
        return {
            **dataset,
            "meta": {
                **dataset.get("meta", {}),
                "prototypeExpanded": False,
                "prototypeRecords": 0,
            },
        }

    with AREAS_PATH.open(encoding="utf-8") as file:
        areas = json.load(file).get("areas", [])

    suffixes = ("센트럴", "리버뷰", "파크힐")
    offsets = ((-0.0038, -0.0032), (0.0031, 0.0044), (0.0052, -0.0021))
    prototypes = []
    for area_index, area in enumerate(areas):
        district = str(area.get("district", "서울")).replace("서울 ", "").strip()
        rent_dongs = area.get("evidence", {}).get("rentDongs", [])
        dong = rent_dongs[0] if rent_dongs else area.get("name", "주요지역")
        for variant, (suffix, offset) in enumerate(zip(suffixes, offsets), start=1):
            approval_year = 1998 + (area_index * 5 + variant * 4) % 26
            households = 280 + (area_index * 173 + variant * 137) % 1120
            building_count = 3 + (area_index + variant * 2) % 12
            prototypes.append(
                {
                    "id": f"P-{area.get('id', area_index)}-{variant}",
                    "name": f"{area.get('name', '서울')} {suffix}",
                    "category": "아파트",
                    "address": f"서울특별시 {district} {dong} 프로토타입 단지 {variant}",
                    "district": district,
                    "dong": dong,
                    "lat": round(float(area.get("lat", 37.55)) + offset[0], 7),
                    "lng": round(float(area.get("lng", 126.98)) + offset[1], 7),
                    "households": households,
                    "buildingCount": building_count,
                    "approvalDate": f"{approval_year}-03-01",
                    "approvalYear": approval_year,
                    "housingType": "분양",
                    "heating": "개별난방" if variant != 2 else "지역난방",
                    "managementMethod": "위탁관리",
                    "parkingCount": round(households * (0.92 + variant * 0.08)),
                    "grossFloorAreaM2": round(households * (82 + variant * 9), 2),
                    "sourceUpdatedAt": "프로토타입",
                    "prototype": True,
                }
            )

    expanded = {**dataset, "apartments": [*dataset.get("apartments", []), *prototypes]}
    expanded["meta"] = {
        **dataset.get("meta", {}),
        "recordsWithCoordinates": len(expanded["apartments"]),
        "prototypeExpanded": True,
        "prototypeRecords": len(prototypes),
        "note": (
            "OpenAptInfo 5건 미리보기에 UI 검증용 프로토타입 단지 추가 데이터. "
            "서울시 API 키 연결 시 전체 실데이터로 자동 교체"
        ),
    }
    return expanded


def apply_coordinate_fixes(dataset: dict) -> dict:
    """원천 좌표가 실제 주소와 5km 넘게 어긋난 단지를 고치고, 위치를 찾지 못한 단지는 뺀다.

    근거와 조회 방법은 data/apartment-coordinate-fixes.json에 있다. 실시간 API를 써도 같은 원천이라 똑같이 적용한다."""
    try:
        with FIXES_PATH.open(encoding="utf-8") as file:
            table = json.load(file)
    except (OSError, ValueError):
        return dataset
    fixes = {item["id"]: item for item in table.get("fixes", [])}
    hidden = {item["id"] for item in table.get("hidden", [])}
    apartments = []
    for item in dataset.get("apartments", []):
        if item.get("id") in hidden:
            continue
        fix = fixes.get(item.get("id"))
        if fix:
            item = {**item, "lat": fix["lat"], "lng": fix["lng"], "coordinatePrecision": fix["precision"],
                    "coordinateFixed": True}
        apartments.append(item)
    meta = {**dataset.get("meta", {}), "coordinateFixes": {
        "checkedAt": table.get("meta", {}).get("checkedAt"), "fixed": len(fixes), "hidden": len(hidden)}}
    return {**dataset, "apartments": apartments, "meta": meta}


def _snapshot_dataset() -> dict:
    """좌표 보정까지 끝낸 스냅샷. 파일이 바뀌기 전까지는 1.7MB JSON을 요청마다 다시 읽지 않는다."""
    signature = tuple(path.stat().st_mtime_ns if path.exists() else 0 for path in (SNAPSHOT_PATH, AREAS_PATH, FIXES_PATH))
    cached = _CACHE.get("snapshot")
    if not cached or cached["signature"] != signature:
        cached = _CACHE["snapshot"] = {"signature": signature, "dataset": apply_coordinate_fixes(load_snapshot())}
    return cached["dataset"]


def load_apartment_dataset() -> tuple[dict, str, str]:
    key = seoul_open_api_key()
    if not key:
        return _snapshot_dataset(), "snapshot", ""
    cache_key = f"live:{key[:4]}"
    if cache_key in _CACHE:
        return _CACHE[cache_key], "live_api", ""
    # 전체 수집은 한 번에 하나만 돈다. 그동안 온 요청과, 실패 후 LIVE_RETRY_SECONDS 동안의 요청은 스냅샷으로 답한다.
    if time.monotonic() >= _CACHE.get("retry_at", 0.0) and _LIVE_LOCK.acquire(blocking=False):
        try:
            if cache_key not in _CACHE:
                _CACHE[cache_key] = apply_coordinate_fixes(fetch_live_dataset(key))
            return _CACHE[cache_key], "live_api", ""
        except Exception as exc:  # noqa: BLE001 - 외부 API가 어떻게 실패하든 스냅샷으로 서비스를 잇는다.
            _CACHE["retry_at"] = time.monotonic() + LIVE_RETRY_SECONDS
            request_guard.log_failure(None, exc, "seoul_apartment_api_error")
        finally:
            _LIVE_LOCK.release()
    # 오류 원문에는 외부 API 주소(인증키 포함)가 섞일 수 있어 접속자에게는 고정 문구만 준다.
    failed = time.monotonic() < _CACHE.get("retry_at", 0.0)
    reason = "서울 공동주택 API 응답 없음" if failed else "서울 공동주택 실시간 데이터 수집 중"
    return _snapshot_dataset(), "snapshot_fallback", f"{reason} · 스냅샷 데이터 사용"


def parse_bounds(value: str) -> tuple[float, float, float, float] | None:
    if not value:
        return None
    try:
        south, west, north, east = [float(part) for part in value.split(",")]
    except ValueError:
        return None
    if south > north:
        south, north = north, south
    if west > east:
        west, east = east, west
    return south, west, north, east


def in_bounds(item: dict, bounds: tuple[float, float, float, float] | None) -> bool:
    if not bounds:
        return True
    south, west, north, east = bounds
    return south <= float(item["lat"]) <= north and west <= float(item["lng"]) <= east


def cluster_step(zoom: int) -> float:
    if zoom >= 15:
        return 0
    if zoom >= 14:
        return 0.006
    if zoom >= 13:
        return 0.01
    if zoom >= 12:
        return 0.018
    if zoom >= 11:
        return 0.03
    return 0.05


def apartment_feature(item: dict, destination: str = "gangnam") -> dict:
    return {"type": "apartment", "pricePreview": build_property_preview(item, destination), **item}


def cluster_price_preview(members: list[dict], destination: str = "gangnam") -> dict:
    previews = [build_property_preview(item, destination) for item in members]
    if not previews:
        return {}
    avg_sale = sum(float(item.get("sale10k") or 0) for item in previews) / len(previews)
    avg_jeonse_ratio = sum(float(item.get("jeonseRatio") or 0) for item in previews) / len(previews)
    avg_commute = sum(float(item.get("commuteMinutes") or 0) for item in previews) / len(previews)
    risk_counts = {"high": 0, "warning": 0, "low": 0}
    for item in previews:
        key = item.get("riskLevelKey") or "low"
        risk_counts[key] = risk_counts.get(key, 0) + 1
    dominant = max(risk_counts.items(), key=lambda pair: pair[1])[0]
    return {
        "sale10k": round(avg_sale),
        "jeonseRatio": round(avg_jeonse_ratio, 1),
        "commuteMinutes": round(avg_commute),
        "commuteLabel": f"{round(avg_commute)}분",
        "riskLevelKey": dominant,
        "riskCounts": risk_counts,
    }


def cluster_apartments(apartments: list[dict], zoom: int, destination: str = "gangnam") -> list[dict]:
    step = cluster_step(zoom)
    if not step:
        return [apartment_feature(item, destination) for item in apartments]

    buckets: dict[tuple[int, int], list[dict]] = {}
    for item in apartments:
        key = (math.floor(float(item["lat"]) / step), math.floor(float(item["lng"]) / step))
        buckets.setdefault(key, []).append(item)

    features: list[dict] = []
    for key, members in buckets.items():
        if len(members) == 1:
            features.append(apartment_feature(members[0], destination))
            continue
        total_households = sum(int(item.get("households") or 0) for item in members)
        districts = sorted({item.get("district", "") for item in members if item.get("district")})
        sample_names = [item["name"] for item in sorted(members, key=lambda item: item.get("households", 0), reverse=True)[:3]]
        features.append(
            {
                "type": "cluster",
                "id": f"apt-cluster-{key[0]}-{key[1]}",
                "lat": round(sum(float(item["lat"]) for item in members) / len(members), 7),
                "lng": round(sum(float(item["lng"]) for item in members) / len(members), 7),
                "count": len(members),
                "households": total_households,
                "districts": districts[:4],
                "sampleNames": sample_names,
                "pricePreview": cluster_price_preview(members, destination),
            }
        )
    return features


def apartments_response(raw: dict[str, list[str]]) -> dict:
    dataset, source_mode, source_error = load_apartment_dataset()
    meta = dataset.get("meta", {})
    apartments = list(dataset.get("apartments", []))
    bounds = parse_bounds(raw.get("bounds", [""])[0])
    district = raw.get("district", [""])[0].strip()
    search = raw.get("q", [""])[0].strip().lower()
    destination = raw.get("destination", ["gangnam"])[0].strip() or "gangnam"
    try:
        zoom = int(float(raw.get("zoom", [11])[0]))
    except (TypeError, ValueError):
        zoom = 11
    cluster = raw.get("cluster", ["true"])[0].lower() != "false"
    try:
        limit = int(raw.get("limit", [5000])[0])
    except (TypeError, ValueError):
        limit = 5000
    limit = max(1, min(limit, 10000))

    filtered = [item for item in apartments if in_bounds(item, bounds)]
    if district:
        filtered = [item for item in filtered if item.get("district") == district]
    if search:
        filtered = [
            item
            for item in filtered
            if search in item.get("name", "").lower()
            or search in item.get("address", "").lower()
            or search in item.get("dong", "").lower()
        ]
    filtered = filtered[:limit]
    features = cluster_apartments(filtered, zoom, destination) if cluster else [apartment_feature(item, destination) for item in filtered]

    return {
        "ok": True,
        "meta": {
            "source": meta.get("source", SOURCE_META),
            "sourceMode": source_mode,
            "sourceError": source_error,
            "complete": bool(meta.get("complete")),
            "totalRecords": int(meta.get("totalRecords") or len(apartments)),
            "availableRecords": int(meta.get("recordsWithCoordinates") or len(apartments)),
            "prototypeExpanded": bool(meta.get("prototypeExpanded")),
            "prototypeRecords": int(meta.get("prototypeRecords") or 0),
            "filteredRecords": len(filtered),
            "returnedFeatures": len(features),
            "clustered": cluster and cluster_step(zoom) > 0,
            "zoom": zoom,
            "destination": destination,
            "boundsApplied": bool(bounds),
            "generatedAt": meta.get("generatedAt", ""),
            "note": meta.get("note", ""),
        },
        "features": features,
        "integrations": apartment_credential_status(),
    }
