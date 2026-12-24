"""MoveValue data adapters for route and living-SOC evidence.

The adapters are intentionally dependency-free so the contest prototype can be
rebuilt in a clean Python environment. Live transit routing is optional and
falls back to a straight-line estimate when an API key is not configured.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from env_loader import load_dotenv  # noqa: E402
from public_files import osm, position, read_csv  # noqa: E402


load_dotenv()

DESTINATIONS = {
    "dunsan": {"name": "둔산·시청", "lat": 36.3514, "lng": 127.3866},
    "daejeonStation": {"name": "대전역·원도심", "lat": 36.3322, "lng": 127.4346},
    "daedeok": {"name": "대덕연구단지", "lat": 36.3848, "lng": 127.3678},
    "technoValley": {"name": "대덕테크노밸리", "lat": 36.4231, "lng": 127.3888},
    "yuseong": {"name": "유성온천·충남대", "lat": 36.3537, "lng": 127.3416},
}

OD_SAY_ENDPOINT = "https://api.odsay.com/v1/api/searchPubTransPathT"
OD_SAY_KEY_ENV = "ODSAY_API_KEY"
OD_SAY_ALT_KEY_ENV = "MOVEVALUE_ODSAY_API_KEY"

SOC_RADIUS_METERS = 1600
SAFETY_ENV_RADIUS_METERS = 1800

# 상가정보에는 법인명이 섞이거나 잘린 상호가 있다. 병원 이름만 남기고, 남지 않는 곳은 주소로 바로잡는다.
HOSPITAL_PREFIX = re.compile(r"^.*?(?:의료재단|학교법인을지학원|가톨릭학원가톨릭대학교|천성원-)")
HOSPITAL_NAMES = {"대전광역시 중구 목중로 29": "대전선병원"}
# 지번 주소만 있고 같은 필지 좌표가 없다. 앞뒤 필지(원내동 90-15·90-16·100-1·100-2) 사이로 둔다(약 100m 오차).
POLICE_POINTS = {"진잠파출소": (36.3013, 127.3201)}


def clamp(value: float, low: int = 0, high: int = 100) -> int:
    return round(max(low, min(high, value)))


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6_371_000
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lam = math.radians(lng2 - lng1)
    a = math.sin(delta_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lam / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _odsay_key() -> str:
    return os.getenv(OD_SAY_KEY_ENV, "").strip() or os.getenv(OD_SAY_ALT_KEY_ENV, "").strip()


def _query_odsay_minutes(area_def: dict[str, Any], destination: dict[str, Any], api_key: str) -> int:
    params = {
        "SX": area_def["lng"],
        "SY": area_def["lat"],
        "EX": destination["lng"],
        "EY": destination["lat"],
        "apiKey": api_key,
        "output": "json",
    }
    url = f"{OD_SAY_ENDPOINT}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "MoveValue/0.1"})
    with urllib.request.urlopen(request, timeout=12) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if payload.get("error"):
        message = payload["error"].get("msg") or payload["error"].get("message") or "ODsay error"
        raise RuntimeError(message)

    paths = payload.get("result", {}).get("path") or []
    times = []
    for path in paths:
        total_time = path.get("info", {}).get("totalTime")
        if isinstance(total_time, (int, float)) and total_time > 0:
            times.append(int(round(total_time)))
    if not times:
        raise RuntimeError("ODsay response has no route totalTime")
    return min(times)


def estimated_transit_minutes(area_def: dict[str, Any], destination: dict[str, Any]) -> int:
    """추천 화면과 같은 직선거리 추정식(10분 + 1km당 2.9분, 최소 12분)."""
    km = haversine_meters(area_def["lat"], area_def["lng"], destination["lat"], destination["lng"]) / 1000
    return max(12, math.floor(10 + 2.9 * km + 0.5))


def build_commute_minutes(area_def: dict[str, Any], pause_seconds: float = 0.12) -> tuple[dict[str, int], dict[str, Any]]:
    """Return commute minutes and source evidence.

    With ODSAY_API_KEY set, each origin-destination pair is refreshed from the
    public-transit routing API. Any failed route keeps the straight-line estimate
    so dataset generation remains reproducible without credentials.
    """

    minutes = {key: estimated_transit_minutes(area_def, value) for key, value in DESTINATIONS.items()}
    api_key = _odsay_key()
    fallback_destinations = list(DESTINATIONS)
    errors = {}
    if api_key:
        fallback_destinations = []
        for destination_id, destination in DESTINATIONS.items():
            try:
                minutes[destination_id] = _query_odsay_minutes(area_def, destination, api_key)
                time.sleep(pause_seconds)
            except Exception as exc:  # noqa: BLE001 - fallback is intentional for offline rebuilds.
                fallback_destinations.append(destination_id)
                errors[destination_id] = str(exc)
    live = bool(api_key) and len(fallback_destinations) < len(DESTINATIONS)
    return minutes, {
        "commuteSource": "ODsay 대중교통 경로 API" if live else "직선거리 추정(10분 + 1km당 2.9분)",
        "commuteMode": "distance_estimate" if not live else "odsay_api_with_estimate" if fallback_destinations else "odsay_api",
        "commuteProvider": "odsay" if live else "estimate",
        "apiKeyEnv": OD_SAY_KEY_ENV,
        "fallbackUsed": bool(fallback_destinations),
        "fallbackDestinations": fallback_destinations,
        "errors": errors,
    }


def hospital_name(row: dict[str, str]) -> str:
    fixed = HOSPITAL_NAMES.get(row["도로명주소"].strip())
    if fixed:
        return fixed
    match = re.match(r".*?병원", HOSPITAL_PREFIX.sub("", row["상호명"].strip()))
    return match.group(0) if match else ""


def load_facilities(stores: list[dict[str, str]], locator: Any) -> list[dict[str, Any]]:
    """병원급 의료기관, 초·중·고, 공원, 지구대·파출소의 이름과 좌표."""
    found: dict[tuple[str, str], list[tuple[float, float]]] = {}
    police: dict[str, tuple[float, float]] = {}

    def add(category: str, name: str, point: tuple[float, float]) -> None:
        places = found.setdefault((category, name), [])
        # 같은 시설이 여러 번 실린 기록은 합치고, 이름만 같은 다른 공원은 남긴다.
        if not places or category == "park" and all(haversine_meters(*point, *other) > 500 for other in places):
            places.append(point)

    for row in stores:
        if row["상권업종소분류명"] in {"종합병원", "일반병원"} and (name := hospital_name(row)):
            add("hospital", name, (float(row["위도"]), float(row["경도"])))
    for item in osm("osm-places.json"):
        tags, name = item["tags"], " ".join(item["tags"]["name"].split())
        if tags.get("amenity") == "school" and re.search(r"(초등|중|고등)학교$", name):
            add("school", name, position(item))
        elif tags.get("leisure") == "park" and "공원" in name:
            add("park", re.sub(r"\s*\([A-Za-z -]+\)$|\s", "", name), position(item))
        elif tags.get("amenity") == "police":
            police[name] = position(item)
    for row in read_csv("police.csv"):
        if not row["시도청"].startswith("대전"):
            continue
        name, address = f"{row['관서명']}{row['구분']}", " ".join(row["주소"].split())
        place = locator.locate(address)
        point = police.get(name) or (place[0] if place else POLICE_POINTS.get(name))
        if not point:
            raise ValueError(f"위치를 찾지 못한 치안시설: {row}")
        add("police", name, point)
    return [{"category": category, "name": name, "lat": lat, "lng": lng}
            for (category, name), places in found.items() for lat, lng in places]


def _nearest_facility(
    area_def: dict[str, Any],
    category: str,
    facilities: list[dict[str, Any]],
) -> dict[str, Any]:
    candidates = [item for item in facilities if item["category"] == category]
    nearest = min(
        candidates,
        key=lambda item: haversine_meters(area_def["lat"], area_def["lng"], item["lat"], item["lng"]),
    )
    distance = haversine_meters(area_def["lat"], area_def["lng"], nearest["lat"], nearest["lng"])
    return {"name": nearest["name"], "distanceMeters": round(distance)}


def _within(area_def: dict[str, Any], facilities: list[dict[str, Any]], categories: set[str], radius: int) -> list[dict[str, Any]]:
    items = [
        {"category": item["category"], "name": item["name"],
         "distanceMeters": round(haversine_meters(area_def["lat"], area_def["lng"], item["lat"], item["lng"]))}
        for item in facilities if item["category"] in categories
    ]
    return sorted((item for item in items if item["distanceMeters"] <= radius), key=lambda item: item["distanceMeters"])


def proximity_score(distance_meters: float, radius: int = SOC_RADIUS_METERS) -> int:
    """추천 점수와 같은 방식. 0m에서 100점, 반경 끝에서 0점."""
    return clamp(100 * (1 - distance_meters / radius))


def build_soc_metrics(area_def: dict[str, Any], facilities: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate hospitals, schools, and parks around an area coordinate."""

    kinds = ("hospital", "school", "park")
    within = _within(area_def, facilities, set(kinds), SOC_RADIUS_METERS)
    nearest = {kind: _nearest_facility(area_def, kind, facilities) for kind in kinds}
    return {
        "score": round(sum(proximity_score(item["distanceMeters"]) for item in nearest.values()) / len(kinds)),
        "source": "소상공인시장진흥공단 상가정보(병원)와 OpenStreetMap(초·중·고, 공원) 좌표 반경 집계",
        "mode": "public_coordinate_snapshot",
        "radiusMeters": SOC_RADIUS_METERS,
        "counts": {kind: sum(item["category"] == kind for item in within) for kind in kinds},
        "nearestFacilities": nearest,
        "facilityRecords": len(within),
        # 가까운 순으로만 자르면 공원만 남는 곳이 많아 종류별로 가까운 세 곳씩 보여 준다.
        "sampleFacilities": sorted((item for kind in kinds for item in [i for i in within if i["category"] == kind][:3]),
                                   key=lambda item: item["distanceMeters"]),
    }


def build_safety_env_metrics(area_def: dict[str, Any], soc_metrics: dict[str, Any], facilities: list[dict[str, Any]]) -> dict[str, Any]:
    """지구대·파출소와 공원 접근성. CCTV와 대기질은 키 없이 받을 수 있는 대전 자료가 없어 비워 둔다."""

    police = _within(area_def, facilities, {"police"}, SAFETY_ENV_RADIUS_METERS)
    park = soc_metrics["nearestFacilities"]["park"]
    return {
        "source": "경찰청 전국 지구대·파출소 주소 현황(일부 위치는 건물번호로 추정), OpenStreetMap 공원",
        "mode": "public_coordinate_snapshot",
        "radiusMeters": SAFETY_ENV_RADIUS_METERS,
        "counts": {"police": len(police), "cctv": None, "park": soc_metrics["counts"]["park"]},
        "nearestFacilities": {"police": _nearest_facility(area_def, "police", facilities), "cctv": None, "park": park},
        "airStation": None,
        "airQualityScore": None,
        "greenScore": proximity_score(park["distanceMeters"]),
        "facilityRecords": len(police),
        "sampleFacilities": police[:6],
    }


def adapter_source_meta() -> dict[str, Any]:
    return {
        "transitSource": {
            "name": "ODsay 대중교통 경로 API 어댑터",
            "url": "https://lab.odsay.com/guide/guide",
            "apiKeyEnv": OD_SAY_KEY_ENV,
            "fallback": "API 키 미설정 또는 호출 실패 시 직선거리 추정값을 사용합니다.",
        },
        "socSource": {
            "name": "대전 생활시설 좌표 스냅샷",
            "radiusMeters": SOC_RADIUS_METERS,
            "datasets": [
                {"name": "소상공인시장진흥공단 상가(상권)정보", "url": "https://www.data.go.kr/data/15083033/fileData.do"},
                {"name": "© OpenStreetMap contributors (ODbL)", "url": "https://www.openstreetmap.org/copyright"},
            ],
        },
        "safetyEnvSource": {
            "name": "대전 치안시설·공원 좌표 스냅샷",
            "radiusMeters": SAFETY_ENV_RADIUS_METERS,
            "datasets": [
                {"name": "경찰청 전국 지구대·파출소 주소 현황", "url": "https://www.data.go.kr/data/15077036/fileData.do"},
                {"name": "© OpenStreetMap contributors (ODbL)", "url": "https://www.openstreetmap.org/copyright"},
            ],
        },
    }
