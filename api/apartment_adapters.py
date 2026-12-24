"""Apartment complex data adapter for the MoveValue map layer."""

from __future__ import annotations

import json
import math
from pathlib import Path

from property_model import DEFAULT_DESTINATION, build_property_preview


ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "data" / "apartments.daejeon.snapshot.json"


def load_apartment_dataset() -> tuple[dict, str, str]:
    """(데이터, 출처 모드, 오류). 대전 단지 목록은 scripts/build_apartment_snapshot.py로 다시 만든다."""
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8")), "snapshot", ""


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


def apartment_feature(item: dict, destination: str = DEFAULT_DESTINATION) -> dict:
    return {"type": "apartment", "pricePreview": build_property_preview(item, destination), **item}


def cluster_price_preview(members: list[dict], destination: str = DEFAULT_DESTINATION) -> dict:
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


def cluster_apartments(apartments: list[dict], zoom: int, destination: str = DEFAULT_DESTINATION) -> list[dict]:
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
    destination = raw.get("destination", [DEFAULT_DESTINATION])[0].strip() or DEFAULT_DESTINATION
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
            "source": meta.get("source", {}),
            "sourceMode": source_mode,
            "sourceError": source_error,
            "complete": bool(meta.get("complete")),
            "totalRecords": int(meta.get("totalRecords") or len(apartments)),
            "availableRecords": int(meta.get("recordsWithCoordinates") or len(apartments)),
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
    }
