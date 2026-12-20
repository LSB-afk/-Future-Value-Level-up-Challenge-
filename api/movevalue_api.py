#!/usr/bin/env python3
"""MoveValue API server.

No external runtime dependency is required. The server exposes JSON API routes
and serves the static web prototype from the same origin.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from apartment_adapters import apartment_credential_status, apartments_response, load_apartment_dataset
from deposit_priority import region_from_address, repayment_priority
from jeonse_verdict import evaluate as evaluate_jeonse, validate_input as validate_jeonse_input
from property_feedback import add_feedback, list_feedback
import precontract_routes
import request_guard
from kakao_safety_adapters import kakao_safety_response, kakao_safety_status
from kakao_soc_adapters import kakao_soc_response, kakao_soc_status
from property_adapters import property_agent_response, property_detail_response
from property_model import build_property_preview, estimate_market, nearest_living_area
from public_cctv_adapters import public_cctv_response, public_cctv_status
from real_estate_price_adapters import price_credential_status
from route_adapters import build_commute_route, credential_status, resolve_location, search_locations_with_kakao
from seoul_air_adapters import seoul_air_response, seoul_air_status


ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
DATA_PATH = ROOT / "data" / "areas.actual.json"
TMAP_TRANSIT_SOURCE_META = {
    "name": "TMAP 대중교통 경로 API 어댑터",
    "url": "https://transit.tmapmobility.com/guide/procedure",
    "apiKeyEnv": "TMAP_APP_KEY",
    "fallback": "API 키 미설정 또는 호출 실패 시 거리 기반 폴백 경로 사용",
}


DESTINATIONS = {
    "gangnam": {"label": "강남 업무지구", "address": "서울 강남구 역삼동", "lat": 37.4979, "lng": 127.0276},
    "yeouido": {"label": "여의도", "address": "서울 영등포구 여의도동", "lat": 37.5219, "lng": 126.9245},
    "seoulStation": {"label": "서울역/도심", "address": "서울 중구 봉래동2가", "lat": 37.5563, "lng": 126.9723},
    "digital": {"label": "구로디지털단지", "address": "서울 구로구 구로동", "lat": 37.4853, "lng": 126.9015},
    "pangyo": {"label": "판교", "address": "경기도 성남시 분당구 삼평동", "lat": 37.3947, "lng": 127.1112},
}
AREA_ADDRESSES = {
    "konkuk": "서울 광진구 화양동",
    "sillim": "서울 관악구 신림동",
    "cheongnyangni": "서울 동대문구 청량리동",
    "wangsimni": "서울 성동구 행당동",
    "guro": "서울 구로구 구로동",
    "gongdeok": "서울 마포구 공덕동",
    "magok": "서울 강서구 마곡동",
    "sangam": "서울 마포구 상암동",
    "gimpoairport": "서울 강서구 공항동",
}

VALID_PERSONAS = {"single", "family", "newlywed", "senior"}
VALID_BUDGET_MODES = {"monthly", "jeonse", "sale"}
BUDGET_LIMITS = {
    "monthly": (0, 150),
    "jeonse": (0, 200000),
    "sale": (0, 400000),
}
PERSONA_DEFAULT_WEIGHTS = {
    "single": {"commute": 30, "cost": 35, "service": 15, "safety": 20},
    "newlywed": {"commute": 25, "cost": 30, "service": 25, "safety": 20},
    "family": {"commute": 15, "cost": 20, "service": 35, "safety": 30},
    "senior": {"commute": 10, "cost": 20, "service": 35, "safety": 35},
}
DEFAULT_WEIGHTS = PERSONA_DEFAULT_WEIGHTS["single"]
SOC_CATEGORY_DEFINITIONS = {
    "medical": {
        "label": "의료",
        "aliases": ["medical", "hospital", "clinic", "pharmacy", "emergency"],
        "targetCount": 3,
    },
    "transport": {
        "label": "교통",
        "aliases": ["transport", "subway", "station", "busStop", "bus_stop", "transferCenter", "transfer_center"],
        "targetCount": 4,
    },
    "convenience": {
        "label": "생활편의",
        "aliases": ["convenience", "convenienceStore", "convenience_store", "mart", "bank", "laundry"],
        "targetCount": 6,
    },
    "education": {
        "label": "교육",
        "aliases": ["education", "school", "daycare", "kindergarten", "elementarySchool", "elementary_school", "academy"],
        "targetCount": 4,
    },
    "leisure": {
        "label": "문화·체육",
        "aliases": ["leisure", "library", "culture", "sports", "gym"],
        "targetCount": 3,
    },
    "welfare": {
        "label": "복지시설",
        "aliases": ["welfare", "communityCenter", "community_center", "welfareCenter", "welfare_center", "seniorWelfare", "senior_welfare"],
        "targetCount": 3,
    },
}
SOC_PERSONA_WEIGHTS = {
    "single": {"medical": 15, "transport": 30, "convenience": 35, "education": 5, "leisure": 10, "welfare": 5},
    "family": {"medical": 15, "transport": 15, "convenience": 20, "education": 35, "leisure": 10, "welfare": 5},
    "newlywed": {"medical": 15, "transport": 20, "convenience": 20, "education": 25, "leisure": 15, "welfare": 5},
    "senior": {"medical": 35, "transport": 10, "convenience": 10, "education": 0, "leisure": 15, "welfare": 30},
}


@dataclass
class Query:
    budget: float
    budget_mode: str
    destination: str
    destination_query: str
    destination_location: dict
    persona: str
    weights: dict[str, float]
    limit: int


def deposit_priority_response(payload: dict) -> dict:
    """POST /api/deposit-priority: 보증금 반환 순위 계산. 잘못된 값은 ValueError(→ 400)."""

    def money_value(value, name: str) -> float | None:
        if value in (None, ""):
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise request_guard.PublicError(f"{name}: 숫자(만원) 필요")
        try:
            number_value = float(value)
        except ValueError as exc:
            raise request_guard.PublicError(f"{name}: 숫자(만원) 필요") from exc
        if not math.isfinite(number_value) or number_value < 0:
            raise request_guard.PublicError(f"{name}: 0 이상 숫자 필요")
        return number_value

    def text_value(name: str) -> str | None:
        value = payload.get(name)
        if value is not None and not isinstance(value, str):
            raise request_guard.PublicError(f"{name}: 문자열 필요")
        return value or None

    mortgages = payload.get("mortgages") or []
    if not isinstance(mortgages, list) or not all(isinstance(m, dict) for m in mortgages):
        raise request_guard.PublicError("mortgages: [{amount10k, registered}] 배열 필요")
    mortgages = [
        # 금액이 비어 있으면 0이 아니라 '모름'(None)이다. 0으로 바꾸면 근저당이 없는 것처럼 계산된다(전체 QA Astra-05).
        {"amount10k": money_value(m.get("amount10k"), "mortgages.amount10k"),
         "registered": m.get("registered") if isinstance(m.get("registered"), str) else None}
        for m in mortgages
    ]
    deposit = money_value(payload.get("deposit10k"), "deposit10k")
    if not deposit:
        raise request_guard.PublicError("필수 입력 · deposit10k(보증금, 만원)")
    prop = payload.get("property") or {}
    if not isinstance(prop, dict):
        raise request_guard.PublicError("property: 객체 필요")
    return repayment_priority(
        deposit,
        money_value(payload.get("housePrice10k"), "housePrice10k"),
        text_value("region") or region_from_address(text_value("address") or ""),
        text_value("moveInDate"),
        text_value("fixedDate"),
        mortgages,
        money_value(payload.get("priorTenants10k"), "priorTenants10k"),
        text_value("taxArrears") or "unknown",
        mortgage_status="none" if payload.get("noMortgage") is True else "auto",
        housing_type=prop.get("housingType") or text_value("housingType") or "",
    )


def verify_trade_price(payload: dict) -> dict:
    """판정 요청을 서버가 가진 단지 데이터로 다시 맞춘다.

    - 화면이 '실거래' 집값이라고 보낸 값은 단지(apt:ID) 상세가 실제로 실거래이고 금액도 같을 때만 인정한다.
      확인할 수 없으면 '추정'으로 낮춘다. 추정 집값으로는 '안심' 등급이 나오지 않는다.
    - 공시가격이 API 값이 아닌 추정값 그대로면 빼서, HUG 126% 점검이 추정값으로 판정하지 않게 한다.
      사용자가 직접 고친 공시가격은 그대로 둔다.
    - 건물 용도를 화면 기본값(주거용)으로 보냈으면 건축물대장 결과로 바꾼다.
    """
    price = dict(payload.get("price") or {})
    key = str(payload.get("key") or "")
    apartment_id = key[4:] if key.startswith("apt:") else None
    listing = re.fullmatch(r"listing:([^:]+)-L[1-4]", key)
    if listing:
        apartment_id = listing.group(1)
    detail = None
    if apartment_id:
        try:
            candidate = property_detail_response({"id": [apartment_id]})["detail"]
        except (ValueError, KeyError):
            candidate = None
        # The property search also accepts partial names. Only an exact ID can establish evidence.
        # The report address must be that complex's address: otherwise one complex's trade price could be
        # combined with registry evidence issued for another address (보안 감사 2026-12-19).
        if candidate and candidate.get("id") == apartment_id:
            address = (payload.get("property") or {}).get("address")
            if address and address == candidate.get("address"):
                detail = candidate
    notes = [payload["sourceDowngraded"]] if payload.get("sourceDowngraded") else []
    if price.get("source") == "trade":
        server_price = (detail or {}).get("price") or {}
        claimed = number(price.get("value10k"), -1)
        server_values = {number(server_price.get(k)) for k in ("recentSale10k", "saleMedian10k") if server_price.get(k)}
        confirmed = bool(server_price.get("saleLive")) and claimed in server_values
        if not confirmed:
            price["source"] = "estimate"
            notes.append("trade→estimate")
        elif server_price.get("saleMedian10k") and claimed != number(server_price["saleMedian10k"]):
            # 화면은 최근 1건을 보내지만, 판정은 Agent·위험 카드와 같은 기준(같은 평형 12개월 중앙값)으로 맞춘다.
            price["value10k"] = server_price["saleMedian10k"]
            notes.append("실거래 최근 1건→같은 평형 중앙값")
    server_price = (detail or {}).get("price") or {}
    # '공시가격 API'·'전세 실거래' 출처도 서버 단지 데이터와 금액이 같을 때만 인정한다.
    if price.get("officialSource") == "public" and not (
            server_price.get("officialPriceLive")
            and number(price.get("official10k"), -1) == number(server_price.get("officialPrice10k"), -2)):
        price["officialSource"] = "input" if price.get("official10k") is not None else "none"
        notes.append("public→" + price["officialSource"])
    market = dict(payload.get("market") or {})
    if market.get("source") == "trade":
        server_rents = {number(server_price.get(k)) for k in ("recentJeonse10k", "jeonseMedian10k") if server_price.get(k)}
        if not (server_price.get("jeonseLive") and number(market.get("jeonse10k"), -1) in server_rents):
            market["source"] = "estimate"
            notes.append("전세 trade→estimate")
        payload = {**payload, "market": market}
    if detail:
        if (not server_price.get("officialPriceLive") and price.get("official10k") is not None
                and number(price.get("official10k")) == number(server_price.get("officialPrice10k"), -1)
                and price.get("basis") != "official"):
            price.pop("official10k")
            notes.append("추정 공시가격 제외")
        # 집값 기준을 '공시가격 × 140%'로 골랐는데 그 공시가격이 서버의 추정값 그대로면 추정 집값이다.
        # 매매 실거래 출처가 그대로 따라가 '안심'이 나오던 경로를 막는다(재점검 Astra-02).
        if price.get("basis") == "official":
            official_is_estimate = (not server_price.get("officialPriceLive")
                                    and number(price.get("official10k"), -1) == number(server_price.get("officialPrice10k"), -2))
            if official_is_estimate:
                price["source"] = "estimate"
                notes.append("추정 공시가격 기준→추정")
            elif price.get("source") == "trade":
                price["source"] = "input"
                notes.append("공시가격 기준→입력값")
    elif price.get("basis") == "official" and price.get("source") == "trade":
        price["source"] = "input"
    # 건물 용도를 '공공데이터'로 보냈으면 서버가 건축물대장으로 확인한 값만 인정한다.
    # 대장을 조회하지 못했으면(키 없음·지번 모름·매물 키) '주거용 통과'가 아니라 '미확인'이다.
    building = dict(payload.get("building") or {})
    if building and building.get("source", "public") == "public":
        ledger = (detail or {}).get("buildingLedger") or {}
        if ledger.get("mode") == "live_api":
            building.update(use={"residential": "residential", "nonresidential": "nonresidential"}.get(ledger.get("use"), "unknown"),
                            ledgerNote=ledger.get("note"))
        else:
            building.update(use="unknown", ledgerNote=ledger.get("note") or "건축물대장 조회 실패 → 용도 확인 불가. 정부24 건축물대장 발급 후 확인 필요")
        payload = {**payload, "building": building}
    payload = {**payload, "price": price}
    if notes:
        payload["sourceDowngraded"] = ", ".join(notes)
    return payload


def clamp(value: float, minimum: float = 0, maximum: float = 100) -> float:
    return max(minimum, min(maximum, value))


def number(value: object, fallback: float = 0) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return fallback
    if math.isnan(numeric) or math.isinf(numeric):
        return fallback
    return numeric


def budget_target_value(item: dict, mode: str) -> float:
    if mode == "sale":
        return number(item.get("sale10k") or item.get("recentSale10k"))
    if mode == "jeonse":
        return number(item.get("jeonse10k") or item.get("recentJeonse10k"))
    return number(item.get("rentMonthly10k") or item.get("monthlyRent10k"))


def cost_score_for_budget(target_value: float, budget_value: float, mode: str) -> float:
    target = number(target_value)
    budget = number(budget_value)
    if not target:
        return 50
    if not budget:
        return 0
    usage_ratio = target / budget
    if usage_ratio <= 1:
        return clamp(100 - abs(1 - usage_ratio) * 72)
    return clamp(100 - (usage_ratio - 1) * 600)


def soc_count_from_aliases(sources: list[dict], aliases: list[str]) -> tuple[float, bool]:
    count = 0.0
    has_value = False
    for source in sources:
        if not isinstance(source, dict):
            continue
        count = 0.0
        has_value = False
        for alias in aliases:
            if alias in source:
                count += number(source.get(alias))
                has_value = True
        if has_value:
            return count, has_value
    return count, has_value


def score_from_facility_count(count: float, target_count: float) -> float:
    return clamp(45 + min(max(count, 0) / max(target_count, 1), 1) * 55)


def soc_category_scores(area: dict) -> dict[str, int]:
    base_score = clamp(number(area.get("serviceScore", area.get("socScore", 70)), 70))
    soc = area.get("socSummary", {}) if isinstance(area.get("socSummary"), dict) else {}
    evidence = area.get("evidence", {}) if isinstance(area.get("evidence"), dict) else {}
    counts = soc.get("counts", {}) if isinstance(soc.get("counts"), dict) else {}
    category_counts = (
        soc.get("categoryCounts")
        or soc.get("countsByCategory")
        or evidence.get("socCategoryCounts")
        or {}
    )
    category_scores = soc.get("categoryScores") or area.get("socCategoryScores") or evidence.get("socCategoryScores") or {}
    scores: dict[str, int] = {}

    for key, definition in SOC_CATEGORY_DEFINITIONS.items():
        if key in category_scores:
            scores[key] = round(clamp(number(category_scores.get(key), base_score)))
            continue
        if key == "transport":
            scores[key] = round(clamp(number(area.get("transitScore"), base_score)))
            continue
        count, has_value = soc_count_from_aliases(
            [category_counts, counts, evidence.get("socCounts", {})],
            definition["aliases"],
        )
        scores[key] = round(score_from_facility_count(count, definition["targetCount"]) if has_value else base_score)
    return scores


def persona_soc_score(area: dict, persona: str) -> dict:
    scores = soc_category_scores(area)
    weights = SOC_PERSONA_WEIGHTS.get(persona, SOC_PERSONA_WEIGHTS["single"])
    total_weight = sum(weights.values()) or 100
    weighted = sum(number(scores.get(key), 70) * weight for key, weight in weights.items())
    return {
        "score": round(clamp(weighted / total_weight)),
        "categoryScores": scores,
        "weights": weights,
    }


def soc_summary_text(area: dict, persona: str, limit: int = 3) -> str:
    scoring = persona_soc_score(area, persona)
    category_keys = sorted(
        (key for key, weight in scoring["weights"].items() if weight > 0),
        key=lambda key: scoring["weights"][key],
        reverse=True,
    )[:limit]
    return " · ".join(
        f"{SOC_CATEGORY_DEFINITIONS[key]['label']} {scoring['categoryScores'].get(key, 0)}점"
        for key in category_keys
    )


def haversine_km(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> float:
    radius = 6371.0088
    phi1 = math.radians(a_lat)
    phi2 = math.radians(b_lat)
    d_phi = math.radians(b_lat - a_lat)
    d_lambda = math.radians(b_lng - a_lng)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return radius * 2 * math.atan2(math.sqrt(h), math.sqrt(1 - h))


def estimate_commute_minutes(area: dict, destination: str, destination_location: dict | None = None) -> int:
    explicit = area.get("commuteMinutes", {}).get(destination) if destination_location is None else None
    if explicit:
        return int(explicit)

    dest = destination_location or DESTINATIONS[destination]
    km = haversine_km(float(area["lat"]), float(area["lng"]), dest["lat"], dest["lng"])
    transfer_penalty = max(2, 10 - float(area.get("transitScore", 70)) / 15)
    return int(round(10 + km * 2.65 + transfer_penalty))


def recommendation_reason(area: dict, minutes: int, query: Query) -> str:
    evidence = area.get("evidence", {})
    safety_counts = evidence.get("safetyEnvCounts") or area.get("safetyEnvSummary", {}).get("counts", {})
    target_value = round(budget_target_value(area, query.budget_mode))
    budget_delta = round(float(query.budget) - target_value)
    destination_label = query.destination_location.get("label") or DESTINATIONS[query.destination]["label"]
    budget_text = "예산 내" if budget_delta >= 0 else f"예산 {abs(budget_delta)}만원 초과"
    soc_text = soc_summary_text(area, query.persona)
    budget_label = {"monthly": "월세", "jeonse": "전세", "sale": "매매"}.get(query.budget_mode, "월세")
    return (
        f"{destination_label}까지 {minutes}분, {budget_label} {target_value}만원, "
        f"{soc_text}, "
        f"치안시설 {safety_counts.get('police', 0)}개·CCTV {safety_counts.get('cctv', 0)}대 근거로 "
        f"{budget_text} 생활권"
    )


def normalize_query(raw: dict[str, list[str]]) -> Query:
    def number(name: str, default: float, minimum: float, maximum: float) -> float:
        try:
            value = float(raw.get(name, [default])[0])
        except (TypeError, ValueError):
            value = default
        return clamp(value, minimum, maximum)

    destination = raw.get("destination", ["gangnam"])[0]
    if destination not in DESTINATIONS:
        destination = "gangnam"

    destination_query = raw.get("destinationQuery", [""])[0].strip()
    destination_address = raw.get("destinationAddress", [""])[0].strip()
    if destination_query:
        validate_destination_scope(destination_query, destination_address)
    destination_location = dict(DESTINATIONS[destination])
    destination_lat = raw.get("destinationLat", [""])[0].strip()
    destination_lng = raw.get("destinationLng", [""])[0].strip()
    if destination_lat and destination_lng:
        try:
            destination_location = {
                "label": destination_query or DESTINATIONS[destination]["label"],
                "address": destination_address or destination_query or DESTINATIONS[destination]["address"],
                "lat": float(destination_lat),
                "lng": float(destination_lng),
                "source": "prototype_address_input" if destination_query else "preset",
            }
        except ValueError:
            destination_location = dict(DESTINATIONS[destination])
    elif destination_query:
        resolved = resolve_location(destination_address or destination_query, known_locations())
        destination_location = {
            **resolved,
            "label": destination_query,
            "address": destination_address or destination_query,
        }

    persona = raw.get("persona", ["single"])[0]
    if persona not in VALID_PERSONAS:
        persona = "single"

    budget_mode = raw.get("budgetMode", ["monthly"])[0]
    if budget_mode not in VALID_BUDGET_MODES:
        budget_mode = "monthly"

    default_weights = PERSONA_DEFAULT_WEIGHTS.get(persona, DEFAULT_WEIGHTS)
    weights = {
        "commute": number("commuteWeight", default_weights["commute"], 0, 100),
        "cost": number("costWeight", default_weights["cost"], 0, 100),
        "service": number("serviceWeight", default_weights["service"], 0, 100),
        "safety": number("safetyWeight", default_weights["safety"], 0, 100),
    }

    try:
        limit = int(raw.get("limit", [8])[0])
    except (TypeError, ValueError):
        limit = 8

    budget_min, budget_max = BUDGET_LIMITS[budget_mode]
    budget = number("budget", 0, budget_min, budget_max)
    # 예산이 0이면 cost_score_for_budget이 모든 후보에 0점을 주고, 순위는 나오지만
    # 총점만 눌린 결과가 정상처럼 내려간다. 조용히 틀린 순위 대신 입력을 요구한다.
    if not budget:
        label = {"monthly": "월 주거 예산", "jeonse": "전세 예산", "sale": "매매 예산"}[budget_mode]
        raise request_guard.PublicError(f"입력 필요 · {label}")

    return Query(
        budget=budget,
        budget_mode=budget_mode,
        destination=destination,
        destination_query=destination_query,
        destination_location=destination_location,
        persona=persona,
        weights=weights,
        limit=max(1, min(limit, 50)),
    )


def load_dataset() -> dict:
    with DATA_PATH.open(encoding="utf-8") as file:
        return json.load(file)


def runtime_meta(meta: dict) -> dict:
    return {
        **meta,
        "transitSource": TMAP_TRANSIT_SOURCE_META,
    }


def destination_addresses() -> dict[str, str]:
    return {key: value["address"] for key, value in DESTINATIONS.items()}


def compact_location_text(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def seoul_dong_parts(*values: object) -> dict:
    text = " ".join(str(value or "") for value in values)
    compact = compact_location_text(text)
    district_match = re.search(r"서울(?:특별시)?([가-힣]+구)", compact)
    tail = compact[district_match.end():] if district_match else ""
    dong_match = re.search(r"([가-힣]+동(?:\d가)?)", tail) if district_match else None
    road_match = re.search(r"([가-힣0-9]+(?:대로|로|길)(?:\d+길)?)", tail) if district_match else None
    return {
        "ok": bool("서울" in compact and district_match and (dong_match or road_match)),
        "district": district_match.group(1) if district_match else "",
        "dong": dong_match.group(1) if dong_match else "",
        "road": road_match.group(1) if road_match else "",
    }


def _average_location(items: list[dict]) -> tuple[float, float]:
    lat_values = [float(item.get("lat")) for item in items if item.get("lat") is not None]
    lng_values = [float(item.get("lng")) for item in items if item.get("lng") is not None]
    return sum(lat_values) / len(lat_values), sum(lng_values) / len(lng_values)


SEOUL_DISTRICT_DISPLAY_ORDER = [
    "강서구",
    "강북구",
    "영등포구",
    "양천구",
    "성동구",
    "동대문구",
    "중랑구",
    "강남구",
    "종로구",
    "강동구",
    "관악구",
    "광진구",
    "구로구",
    "금천구",
    "노원구",
    "도봉구",
    "동작구",
    "마포구",
    "서대문구",
    "서초구",
    "성북구",
    "송파구",
    "용산구",
    "은평구",
    "중구",
]


def _scope_match_text(*values: object) -> str:
    return compact_location_text(" ".join(str(value or "") for value in values)).replace("서울특별시", "서울시")


def _district_sort_key(district: str) -> tuple[int, str]:
    try:
        return (SEOUL_DISTRICT_DISPLAY_ORDER.index(district), district)
    except ValueError:
        return (len(SEOUL_DISTRICT_DISPLAY_ORDER), district)


def _find_district_in_query(compact_query: str, districts: list[str]) -> str:
    for district in sorted(districts, key=len, reverse=True):
        district_compact = _scope_match_text(district)
        if district_compact and district_compact in compact_query:
            return district
    return ""


def _find_dong_in_query(compact_query: str, dongs: list[str]) -> str:
    for dong in sorted(dongs, key=len, reverse=True):
        dong_compact = _scope_match_text(dong)
        if dong_compact and dong_compact in compact_query:
            return dong
    return ""


def hierarchical_local_location_suggestions(query: str, limit: int) -> list[dict]:
    compact_query = _scope_match_text(query)
    if not compact_query:
        return []

    apartment_dataset, _, _ = load_apartment_dataset()
    by_district: dict[str, list[dict]] = {}
    by_dong: dict[tuple[str, str], list[dict]] = {}
    for apartment in apartment_dataset.get("apartments", []):
        district = str(apartment.get("district") or "").strip()
        dong = str(apartment.get("dong") or "").strip()
        if not district or apartment.get("lat") is None or apartment.get("lng") is None:
            continue
        by_district.setdefault(district, []).append(apartment)
        if dong:
            by_dong.setdefault((district, dong), []).append(apartment)

    districts = sorted(by_district, key=_district_sort_key)
    selected_district = _find_district_in_query(compact_query, districts)
    dongs = sorted({dong for district, dong in by_dong if district == selected_district}) if selected_district else []
    selected_dong = _find_dong_in_query(compact_query, dongs) if dongs else ""
    suggestions: list[dict] = []

    if not selected_district:
        city_query = compact_query in {"서", "서울", "서울시", "서울특별시"} or "서울시".startswith(compact_query)
        if city_query:
            suggestions.append(
                {
                    "type": "city",
                    "label": "서울시",
                    "address": "서울시",
                    "lat": 37.5665,
                    "lng": 126.9780,
                    "district": "",
                    "dong": "",
                    "source": "local_city_scope",
                    "selectable": False,
                    "drilldown": True,
                }
            )
        for district in districts:
            label = f"서울시 {district}"
            match_text = _scope_match_text(label, label.replace("서울시", "서울특별시"), label.replace("서울시", "서울"))
            if not city_query and compact_query not in match_text:
                continue
            lat, lng = _average_location(by_district[district])
            suggestions.append(
                {
                    "type": "district",
                    "label": label,
                    "address": label,
                    "lat": lat,
                    "lng": lng,
                    "district": district,
                    "dong": "",
                    "source": "local_apartment_district",
                    "selectable": False,
                    "drilldown": True,
                }
            )
            if len(suggestions) >= limit:
                return suggestions[:limit]
        return suggestions[:limit]

    district_items = by_district[selected_district]
    district_label = f"서울시 {selected_district}"
    district_lat, district_lng = _average_location(district_items)

    if not selected_dong:
        district_index = compact_query.find(_scope_match_text(selected_district))
        district_tail = compact_query[district_index + len(_scope_match_text(selected_district)):] if district_index >= 0 else ""
        if not district_tail:
            suggestions.append(
                {
                    "type": "district",
                    "label": district_label,
                    "address": district_label,
                    "lat": district_lat,
                    "lng": district_lng,
                    "district": selected_district,
                    "dong": "",
                    "source": "local_apartment_district",
                    "selectable": False,
                    "drilldown": True,
                }
            )
        for dong in dongs:
            label = f"{selected_district} {dong}"
            address = f"서울시 {selected_district} {dong}"
            if compact_query not in _scope_match_text(address, label) and not _scope_match_text(address).startswith(compact_query):
                continue
            dong_lat, dong_lng = _average_location(by_dong[(selected_district, dong)])
            suggestions.append(
                {
                    "type": "dong",
                    "label": label,
                    "address": address,
                    "lat": dong_lat,
                    "lng": dong_lng,
                    "district": selected_district,
                    "dong": dong,
                    "source": "local_apartment_dong",
                    "selectable": True,
                    "drilldown": True,
                }
            )
            if len(suggestions) >= limit:
                return suggestions[:limit]
        return suggestions[:limit]

    dong_items = sorted(
        by_dong.get((selected_district, selected_dong), []),
        key=lambda item: (-(int(item.get("households") or 0)), str(item.get("name") or "")),
    )
    dong_label = f"{selected_district} {selected_dong}"
    dong_address = f"서울시 {selected_district} {selected_dong}"
    dong_lat, dong_lng = _average_location(dong_items)
    suggestions.append(
        {
            "type": "dong",
            "label": dong_label,
            "address": dong_address,
            "lat": dong_lat,
            "lng": dong_lng,
            "district": selected_district,
            "dong": selected_dong,
            "source": "local_apartment_dong",
            "selectable": True,
        }
    )

    return suggestions[:limit]


def local_location_suggestions(query: str, limit: int) -> list[dict]:
    return hierarchical_local_location_suggestions(query, limit)
    compact_query = compact_location_text(query).replace("서울특별시", "서울")
    if not compact_query:
        return []

    apartment_dataset, _, _ = load_apartment_dataset()
    by_district: dict[str, list[dict]] = {}
    by_dong: dict[tuple[str, str], list[dict]] = {}
    for apartment in apartment_dataset.get("apartments", []):
        district = str(apartment.get("district") or "").strip()
        dong = str(apartment.get("dong") or "").strip()
        if not district or apartment.get("lat") is None or apartment.get("lng") is None:
            continue
        by_district.setdefault(district, []).append(apartment)
        if dong:
            by_dong.setdefault((district, dong), []).append(apartment)

    suggestions: list[dict] = []
    for district, items in sorted(by_district.items()):
        label = f"서울특별시 {district}"
        match_blob = f"{label} {label.replace('서울특별시', '서울')}"
        if compact_query not in compact_location_text(match_blob):
            continue

        lat, lng = _average_location(items)
        suggestions.append(
            {
                "type": "district",
                "label": label,
                "address": label,
                "lat": lat,
                "lng": lng,
                "district": district,
                "dong": "",
                "source": "local_apartment_district",
                "selectable": False,
                "hint": "동까지 선택해야 이동 가능",
            }
        )
        for (dong_district, dong), dong_items in sorted(by_dong.items()):
            if dong_district != district:
                continue
            dong_label = f"서울특별시 {district} {dong}"
            dong_blob = f"{dong_label} {dong_label.replace('서울특별시', '서울')}"
            if compact_query not in compact_location_text(dong_blob) and compact_query not in compact_location_text(match_blob):
                continue
            dong_lat, dong_lng = _average_location(dong_items)
            suggestions.append(
                {
                    "type": "dong",
                    "label": dong_label,
                    "address": dong_label,
                    "lat": dong_lat,
                    "lng": dong_lng,
                    "district": district,
                    "dong": dong,
                    "source": "local_apartment_dong",
                    "selectable": True,
                    "hint": "서울 구·동 기준 위치",
                }
            )
            if len(suggestions) >= limit:
                break
        if len(suggestions) >= limit:
            break

    return suggestions[:limit]


def normalize_location_suggestion(location: dict) -> dict:
    parts = seoul_dong_parts(location.get("address"), location.get("roadAddress"), location.get("label"))
    address = str(location.get("address") or location.get("roadAddress") or location.get("label") or "")
    source = str(location.get("source") or "")
    return {
        "type": "place" if "keyword" in source else "address",
        "label": location.get("label") or address,
        "address": address,
        "roadAddress": location.get("roadAddress", ""),
        "lat": location.get("lat"),
        "lng": location.get("lng"),
        "district": parts["district"],
        "dong": parts["dong"],
        "category": location.get("category", ""),
        "source": source,
        "selectable": parts["ok"],
        "hint": "장소 주소의 서울 구·동 확인됨" if parts["ok"] else "서울 구·동 확인 후보만 이동 가능",
    }


def is_residential_destination_suggestion(item: dict) -> bool:
    if item.get("type") == "apartment":
        return True
    text = compact_location_text(" ".join(str(value or "") for value in (
        item.get("label", ""),
        item.get("address", ""),
        item.get("roadAddress", ""),
        item.get("category", ""),
        item.get("apartmentName", ""),
    )))
    return any(
        token in text
        for token in ("아파트", "주거시설", "공동주택", "연립", "다세대", "빌라")
    )


def local_apartment_name_suggestions(query: str, limit: int) -> list[dict]:
    # ponytail: keyless stand-in for Kakao keyword search; substring scan over the local apartment list only.
    compact_query = _scope_match_text(query)
    apartment_dataset, _, _ = load_apartment_dataset()
    suggestions: list[dict] = []
    for apartment in apartment_dataset.get("apartments", []):
        district = str(apartment.get("district") or "").strip()
        dong = str(apartment.get("dong") or "").strip()
        name = str(apartment.get("name") or "").strip()
        if not (district and dong and name) or apartment.get("lat") is None or apartment.get("lng") is None:
            continue
        if compact_query not in _scope_match_text(district, dong, name):
            continue
        suggestions.append(
            {
                "type": "apartment",
                "label": f"{dong} {name}",
                "address": str(apartment.get("address") or f"서울시 {district} {dong}"),
                "lat": apartment.get("lat"),
                "lng": apartment.get("lng"),
                "district": district,
                "dong": dong,
                "apartmentName": name,
                "source": "local_apartment_name",
                "selectable": True,
            }
        )
        if len(suggestions) >= limit:
            break
    return suggestions


def location_suggestions_response(raw: dict[str, list[str]]) -> dict:
    query = single_value(raw, "query").strip()
    try:
        limit = int(single_value(raw, "limit", "8"))
    except ValueError:
        limit = 8
    limit = max(1, min(limit, 30))

    suggestions = local_location_suggestions(query, limit)
    compact_query = compact_location_text(query)
    has_scope_drilldown = any(item.get("drilldown") for item in suggestions)
    should_search_kakao = (
        len(compact_query) >= 2
        and compact_query not in {"서울", "서울시", "서울특별시"}
        and not has_scope_drilldown
    )
    if should_search_kakao and len(suggestions) < limit:
        for location in search_locations_with_kakao(query, limit=limit):
            suggestion = normalize_location_suggestion(location)
            if is_residential_destination_suggestion(suggestion):
                continue
            suggestions.append(suggestion)
            if len(suggestions) >= limit:
                break
    if should_search_kakao and not suggestions:
        suggestions = local_apartment_name_suggestions(query, limit)

    deduped: list[dict] = []
    seen: set[str] = set()
    for item in suggestions:
        # 키 없이 쓰는 단지명 검색 결과는 주거지라도 남긴다. 카카오 장소 검색이 없을 때 고를 수 있는 유일한 후보다.
        if is_residential_destination_suggestion(item) and item.get("source") != "local_apartment_name":
            continue
        key = compact_location_text(f"{item.get('label')}|{item.get('address')}|{item.get('lat')}|{item.get('lng')}")
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)

    # 후보가 없으면 왜 없는지 알려 준다. 키 없이는 역·회사 이름을 찾지 못해 사용자가 멈췄다(전체 QA Q4).
    hint = ""
    if not deduped and compact_query:
        if not credential_status().get("kakao"):
            hint = ("역·회사 이름 검색은 지도 검색(카카오) 연결 필요 → 현재 조회 불가. "
                    "근처 동 이름(예: 역삼동, 서초동) 또는 '구 + 동' 입력 필요")
        else:
            hint = "검색 결과 없음. 서울특별시 내 '구 + 동' 또는 도로명 주소 입력 필요"
    return {
        "ok": True,
        "query": query,
        "requires": "서울특별시 + 구 + 동",
        "hint": hint,
        "suggestions": deduped[:limit],
        "integrations": credential_status(),
    }


def validate_destination_scope(label: str, address: str = "") -> None:
    if not label and not address:
        return
    if not seoul_dong_parts(label, address)["ok"]:
        raise request_guard.PublicError("회사/목적지: 서울특별시 + 구 + 동까지 확인되는 주소·장소 선택 필요")


def decorate_dataset(dataset: dict) -> dict:
    decorated = dict(dataset)
    decorated["meta"] = {
        **runtime_meta(dataset.get("meta", {})),
        "destinationAddresses": destination_addresses(),
        "integrations": credential_status(),
    }
    decorated["areas"] = [
        {
            **area,
            "representativeAddress": AREA_ADDRESSES.get(area["id"], f"{area.get('district', '')} {area.get('station', '')}".strip()),
        }
        for area in dataset.get("areas", [])
    ]
    return decorated


def known_locations() -> dict[str, dict]:
    dataset = load_dataset()
    locations = {
        key: {"label": value["label"], "address": value["address"], "lat": value["lat"], "lng": value["lng"]}
        for key, value in DESTINATIONS.items()
    }
    for key, value in DESTINATIONS.items():
        locations[value["label"]] = locations[key]
        locations[value["address"]] = locations[key]
    for area in dataset.get("areas", []):
        address = AREA_ADDRESSES.get(area["id"], "")
        location = {
            "label": area["name"],
            "address": address,
            "name": area["name"],
            "station": area.get("station", ""),
            "lat": area["lat"],
            "lng": area["lng"],
        }
        locations[area["id"]] = location
        locations[area["name"]] = location
        if address:
            locations[address] = location
        if area.get("station"):
            locations[area["station"]] = location

    apartment_dataset, _, _ = load_apartment_dataset()
    dong_groups: dict[tuple[str, str], list[dict]] = {}
    for apartment in apartment_dataset.get("apartments", []):
        location = {
            "label": apartment.get("name", "아파트"),
            "address": apartment.get("address", ""),
            "name": apartment.get("name", ""),
            "lat": apartment.get("lat"),
            "lng": apartment.get("lng"),
        }
        locations[apartment.get("id", "")] = location
        if apartment.get("name"):
            locations[apartment["name"]] = location
        if apartment.get("address"):
            locations[apartment["address"]] = location
        district = str(apartment.get("district") or "").strip()
        dong = str(apartment.get("dong") or "").strip()
        if district and dong and apartment.get("lat") is not None and apartment.get("lng") is not None:
            dong_groups.setdefault((district, dong), []).append(apartment)
    for (district, dong), apartments in dong_groups.items():
        lat, lng = _average_location(apartments)
        address = f"서울특별시 {district} {dong}"
        location = {
            "label": address,
            "address": address,
            "name": address,
            "lat": lat,
            "lng": lng,
        }
        locations[address] = location
        locations[address.replace("서울특별시", "서울")] = location
    return locations


def score_area(area: dict, query: Query) -> dict:
    custom_destination = query.destination_location if query.destination_query else None
    minutes = estimate_commute_minutes(area, query.destination, custom_destination)
    commute_score = clamp(105 - minutes * 1.18)
    cost_score = cost_score_for_budget(budget_target_value(area, query.budget_mode), query.budget, query.budget_mode)
    safety_env_score = round(float(area.get("safetyScore", 70)) * 0.58 + float(area.get("carbonScore", 70)) * 0.42)
    soc_scoring = persona_soc_score(area, query.persona)
    adjusted = {
        "commute": clamp(commute_score),
        "cost": clamp(cost_score),
        "service": soc_scoring["score"],
        "safety": clamp(safety_env_score),
    }

    total_weight = sum(query.weights.values()) or sum(DEFAULT_WEIGHTS.values())
    weighted = sum(adjusted[key] * query.weights[key] for key in query.weights)
    data_confidence = (float(area.get("dataReadiness", 80)) - 80) * 0.12
    total = clamp(weighted / total_weight + data_confidence)

    result = dict(area)
    result.update(
        {
            "total": round(total),
            "minutes": minutes,
            "adjusted": {key: round(value) for key, value in adjusted.items()},
            "destination": query.destination,
            "destinationLabel": query.destination_location.get("label") or DESTINATIONS[query.destination]["label"],
            "destinationAddress": query.destination_location.get("address") or DESTINATIONS[query.destination]["address"],
            "representativeAddress": AREA_ADDRESSES.get(area["id"], f"{area.get('district', '')} {area.get('station', '')}".strip()),
            "serviceScore": soc_scoring["score"],
            "baseServiceScore": area.get("serviceScore", 0),
            "socCategoryScores": soc_scoring["categoryScores"],
            "socPersonaWeights": soc_scoring["weights"],
            "reasonText": recommendation_reason(area, minutes, query),
        }
    )
    return result


def recommendations(query: Query) -> dict:
    dataset = load_dataset()
    scored = [score_area(area, query) for area in dataset["areas"]]
    scored.sort(key=lambda area: (-area["total"], budget_target_value(area, query.budget_mode) or 999999, area["name"]))
    return {
        "meta": {
            **dataset.get("meta", {}),
            "destination": query.destination,
            "destinationLabel": query.destination_location.get("label") or DESTINATIONS[query.destination]["label"],
            "destinationAddress": query.destination_location.get("address") or DESTINATIONS[query.destination]["address"],
            "destinationLocation": query.destination_location,
            "destinationAddresses": destination_addresses(),
            "persona": query.persona,
            "budget": query.budget,
            "budgetMode": query.budget_mode,
            "weights": query.weights,
            "returned": min(query.limit, len(scored)),
            "totalCandidates": len(scored),
            "integrations": credential_status(),
        },
        "results": scored[: query.limit],
    }


def estimate_apartment_commute_minutes(apartment: dict, area: dict, query: Query) -> int:
    custom_destination = query.destination_location if query.destination_query else None
    base_minutes = estimate_commute_minutes(area, query.destination, custom_destination)
    destination_location = query.destination_location
    apartment_distance = haversine_km(
        float(apartment["lat"]),
        float(apartment["lng"]),
        destination_location["lat"],
        destination_location["lng"],
    )
    area_distance = haversine_km(
        float(area["lat"]),
        float(area["lng"]),
        destination_location["lat"],
        destination_location["lng"],
    )
    return round(clamp(base_minutes + (apartment_distance - area_distance) * 2.2, 10, 120))


def apartment_recommendation_reason(apartment: dict, area: dict, market: dict, minutes: int, query: Query) -> str:
    target_value = round(budget_target_value(market, query.budget_mode))
    budget_delta = round(float(query.budget) - target_value)
    budget_text = "예산 내" if budget_delta >= 0 else f"예산 {abs(budget_delta)}만원 초과"
    soc_text = soc_summary_text(area, query.persona)
    budget_label = {"monthly": "월세", "jeonse": "전세", "sale": "매매"}.get(query.budget_mode, "월세")
    return (
        f"{query.destination_location.get('label') or DESTINATIONS[query.destination]['label']}까지 {minutes}분, {budget_label} {target_value}만원, "
        f"{area.get('name', '')} 기준 {soc_text}를 반영한 "
        f"{budget_text} 아파트"
    )


def score_apartment(apartment: dict, query: Query) -> dict:
    area = nearest_living_area(apartment)
    market = estimate_market(apartment, area)
    preview = build_property_preview(apartment, query.destination)
    minutes = estimate_apartment_commute_minutes(apartment, area, query)
    commute_score = clamp(105 - minutes * 1.18)
    cost_score = cost_score_for_budget(budget_target_value(market, query.budget_mode), query.budget, query.budget_mode)
    neighborhood_safety = float(area.get("safetyScore", 70)) * 0.58 + float(area.get("carbonScore", 70)) * 0.42
    property_safety = 100 - float(preview.get("riskScore") or 0)
    safety_score = neighborhood_safety * 0.85 + property_safety * 0.15
    soc_scoring = persona_soc_score(area, query.persona)
    adjusted = {
        "commute": clamp(commute_score),
        "cost": clamp(cost_score),
        "service": soc_scoring["score"],
        "safety": clamp(safety_score),
    }
    total_weight = sum(query.weights.values()) or sum(DEFAULT_WEIGHTS.values())
    weighted = sum(adjusted[key] * query.weights[key] for key in query.weights)
    data_confidence = (float(area.get("dataReadiness", 80)) - 80) * 0.12
    total = clamp(weighted / total_weight + data_confidence)

    return {
        **apartment,
        "propertyType": "apartment",
        "total": round(total),
        "minutes": minutes,
        "adjusted": {key: round(value) for key, value in adjusted.items()},
        "destination": query.destination,
        "destinationLabel": query.destination_location.get("label") or DESTINATIONS[query.destination]["label"],
        "destinationAddress": query.destination_location.get("address") or DESTINATIONS[query.destination]["address"],
        "representativeAddress": apartment.get("address", ""),
        "rentMonthly10k": market.get("monthlyRent10k", 0),
        "deposit10k": market.get("monthlyDeposit10k", 0),
        "jeonse10k": market.get("recentJeonse10k", 0),
        "sale10k": market.get("recentSale10k", 0),
        "pricePreview": preview,
        "priceSourceMode": market.get("sourceMode", "public_area_proxy"),
        "transitScore": area.get("transitScore", 0),
        "serviceScore": soc_scoring["score"],
        "baseServiceScore": area.get("serviceScore", 0),
        "socCategoryScores": soc_scoring["categoryScores"],
        "socPersonaWeights": soc_scoring["weights"],
        "safetyScore": area.get("safetyScore", 0),
        "carbonScore": area.get("carbonScore", 0),
        "dataReadiness": area.get("dataReadiness", 80),
        "socSummary": area.get("socSummary", {}),
        "safetyEnvSummary": area.get("safetyEnvSummary", {}),
        "recommendedFor": area.get("recommendedFor", []),
        "livingArea": {
            "id": area.get("id", ""),
            "name": area.get("name", ""),
            "district": area.get("district", ""),
            "station": area.get("station", ""),
        },
        "evidence": {
            **area.get("evidence", {}),
            "priceSourceMode": market.get("sourceMode", "public_area_proxy"),
            "livingAreaName": area.get("name", ""),
        },
        "reasonText": apartment_recommendation_reason(apartment, area, market, minutes, query),
    }


def apartment_recommendations(query: Query) -> dict:
    area_dataset = load_dataset()
    apartment_dataset, source_mode, source_error = load_apartment_dataset()
    apartments = apartment_dataset.get("apartments", [])
    scored = [score_apartment(apartment, query) for apartment in apartments]
    scored.sort(key=lambda item: (-item["total"], budget_target_value(item, query.budget_mode) or 999999, item.get("name", "")))
    apartment_meta = apartment_dataset.get("meta", {})
    return {
        "meta": {
            **area_dataset.get("meta", {}),
            "matchingUnit": "apartment",
            "destination": query.destination,
            "destinationLabel": query.destination_location.get("label") or DESTINATIONS[query.destination]["label"],
            "destinationAddress": query.destination_location.get("address") or DESTINATIONS[query.destination]["address"],
            "destinationLocation": query.destination_location,
            "destinationAddresses": destination_addresses(),
            "persona": query.persona,
            "budget": query.budget,
            "budgetMode": query.budget_mode,
            "weights": query.weights,
            "returned": min(query.limit, len(scored)),
            "totalCandidates": len(scored),
            "apartmentSource": apartment_meta.get("source", {}),
            "apartmentSourceMode": source_mode,
            "apartmentSourceError": source_error,
            "apartmentDataComplete": bool(apartment_meta.get("complete")),
            "prototypeExpanded": bool(apartment_meta.get("prototypeExpanded")),
            "prototypeRecords": int(apartment_meta.get("prototypeRecords") or 0),
            "integrations": integration_status(),
        },
        "results": scored[: query.limit],
    }


def single_value(raw: dict[str, list[str]], name: str, default: str = "") -> str:
    return raw.get(name, [default])[0].strip()


def resolve_route_location(raw: dict[str, list[str]], prefix: str, fallback_key: str = "") -> dict:
    lat = single_value(raw, f"{prefix}Lat")
    lng = single_value(raw, f"{prefix}Lng")
    if lat and lng:
        return resolve_location(f"{lat},{lng}", known_locations())

    query = single_value(raw, prefix)
    if query:
        return resolve_location(query, known_locations())

    if fallback_key:
        return resolve_location(fallback_key, known_locations())

    raise request_guard.PublicError(f"{prefix} 위치 값 필요")


def commute_route(raw: dict[str, list[str]]) -> dict:
    origin = resolve_route_location(raw, "origin")
    destination_query = single_value(raw, "destinationQuery")
    destination_address = single_value(raw, "destinationAddress")
    if destination_query:
        validate_destination_scope(destination_query, destination_address)
    destination_key = single_value(raw, "destination", "gangnam")
    destination = resolve_route_location(raw, "destination", destination_address or destination_query or destination_key)
    if destination_query:
        destination["label"] = destination_query
        destination["address"] = destination_address or destination_query
    provider = single_value(raw, "provider", "auto")
    transport_mode = single_value(raw, "transportMode", "transit")
    route = build_commute_route(origin, destination, provider, transport_mode)
    route["credentialStatus"] = credential_status()
    return route


def integration_status() -> dict:
    return {
        **credential_status(),
        **apartment_credential_status(),
        **price_credential_status(),
        **kakao_soc_status(),
        **kakao_safety_status(),
        **seoul_air_status(),
        **public_cctv_status(),
    }


def apartment_health() -> dict:
    dataset, source_mode, source_error = load_apartment_dataset()
    meta = dataset.get("meta", {})
    return {
        "sourceMode": source_mode,
        "sourceError": source_error,
        "complete": bool(meta.get("complete")),
        "totalRecords": int(meta.get("totalRecords") or len(dataset.get("apartments", []))),
        "availableRecords": int(meta.get("recordsWithCoordinates") or len(dataset.get("apartments", []))),
        "prototypeExpanded": bool(meta.get("prototypeExpanded")),
        "prototypeRecords": int(meta.get("prototypeRecords") or 0),
        "source": meta.get("source", {}),
    }


def select_agent_engine() -> tuple:
    """쓸 수 있는 AI 엔진과 그 상태를 고른다: Claude 키가 있으면 Claude, 없으면 로컬 Ollama.

    설정 스위치를 두지 않는 건 두 엔진의 availability()가 이미 정확하기 때문이다.
    키를 안 넣으면 과금이 없는 Ollama로, 키를 넣으면 Claude로 저절로 간다.

    LLM 연동은 선택 의존성이라 요청 시점에만 import한다(정적 빌드는 이 경로를 타지 않는다).
    둘 다 못 쓰면 (None, 사유)를 돌려주고, 호출 측은 규칙 기반 엔진으로 되돌아간다.
    """
    import agent_llm

    remote = agent_llm.availability()
    if remote["available"]:
        return agent_llm, remote

    import agent_ollama

    local = agent_ollama.availability()
    if local["available"]:
        return agent_ollama, local

    local["reason"] = f"Claude: {remote['reason']} / Ollama: {local['reason']}"
    return None, local


AGENT_BODY_BYTES = 256 * 1024
AGENT_UNAVAILABLE = "AI 상담 사용 불가 · 기본 답변 적용"
# 화면이 쓰는 종류의 파일만 내보낸다. 형식도 여기서 정한다(운영체제 설정에 맡기면 PC에 따라 .js가 다른 형식으로 나가고,
# nosniff 헤더 때문에 브라우저가 스크립트를 실행하지 않는다).
_STATIC_TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml; charset=utf-8", ".png": "image/png",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".ico": "image/x-icon", ".webp": "image/webp", ".woff2": "font/woff2",
}
_static_index: dict[Path, tuple] = {}  # app/ 폴더 → (훑은 시각, {주소: 파일})
_static_cache: dict[Path, tuple] = {}  # 파일 → (수정 시각·크기, 본문, gzip 본문, ETag)


def static_target(name: str) -> Path | None:
    """주소에 해당하는 app/ 파일. 내보내도 되는 파일을 미리 훑어 둔 표에서만 찾는다.

    요청 주소로 파일 경로를 만들지 않으므로 상위 폴더로 빠지는 주소, 숨김 파일·폴더(.omc 등), 백업 파일,
    같은 파일을 가리키는 다른 표기('landlord.html/.', 대소문자만 다른 이름)가 통할 길이 없다.
    새 파일이 생겼을 수 있으니, 표에 없는 주소가 오면 1초에 한 번까지만 다시 훑는다."""
    scanned, table = _static_index.get(APP_DIR, (0.0, {}))
    if name not in table and time.monotonic() - scanned > 1:
        table = {}
        for folder, subfolders, names in os.walk(APP_DIR):  # 폴더 바로가기(심볼릭 링크)는 따라가지 않는다
            subfolders[:] = [sub for sub in subfolders if not sub.startswith(".")]
            for path in (Path(folder, file) for file in names if not file.startswith(".")):
                if path.suffix in _STATIC_TYPES and not path.is_symlink():
                    table[path.relative_to(APP_DIR).as_posix()] = path
        _static_index[APP_DIR] = (time.monotonic(), table)
    return table.get(name)


def static_file(target: Path) -> tuple:
    """정적 파일의 본문·gzip 사본·ETag. 파일이 바뀌기 전까지 다시 읽지 않는다."""
    stat = target.stat()
    signature = (stat.st_mtime_ns, stat.st_size)
    entry = _static_cache.get(target)
    if entry is None or entry[0] != signature:
        body = target.read_bytes()
        text = "charset" in _STATIC_TYPES[target.suffix]
        entry = _static_cache[target] = (signature, body, gzip.compress(body, 6) if text else None,
                                         '"' + hashlib.sha256(body).hexdigest()[:24] + '"')
    return entry


_STATUS_LOCK = threading.Lock()
_APARTMENT_SLOTS = threading.BoundedSemaphore(2)


def _agent_status(server):
    # 상태 화면의 조회만 10초간 재사용한다. 상담은 엔진을 직접 다시 확인한다.
    with _STATUS_LOCK:
        until, state = getattr(server, "_agent_status_cache", (0, None))
        if time.monotonic() >= until:
            try:
                state = select_agent_engine()[1]
            except Exception as exc:
                request_guard.log_failure(None, exc)
                state = {"available": False}
            server._agent_status_cache = (time.monotonic() + 10, state)
        return state


class Handler(BaseHTTPRequestHandler):
    timeout = request_guard.IDLE_TIMEOUT_SECONDS  # 멈춘 연결이 스레드를 계속 잡고 있지 못하게 한다

    def setup(self) -> None:
        super().setup()
        # 요청 줄과 헤더 전체에도 기한을 둔다. 한 바이트씩 흘려 보내는 연결은 위의 멈춤 제한에 걸리지 않는다.
        self.rfile = request_guard.request_reader(self.connection)

    def parse_request(self) -> bool:
        # 요청 줄과 헤더를 읽은 직후, 메서드와 상관없이 한 곳에서 검사한다(요청 수 제한, Host 확인).
        return super().parse_request() and request_guard.admit(self)

    def finish(self) -> None:
        request_guard.discard_unread_body(self)
        super().finish()

    def log_message(self, fmt: str, *args) -> None:
        if not getattr(self.server, "quiet", False):
            super().log_message(fmt, *args)

    def log_request(self, code="-", size="-") -> None:
        # 접속 기록에는 경로까지만 남긴다. 쿼리에는 검색한 주소·목적지가 들어 있다.
        self.log_message('"%s %s" %s', getattr(self, "command", None) or "-", request_guard.request_path(self), code)

    def log_error(self, fmt, *args) -> None:
        # 표준 구현의 구문 오류에는 요청 줄 전체가 섞일 수 있다. 응답 코드는 log_request에 남는다.
        self.log_message("HTTP request error")

    def send_response(self, code, message=None) -> None:
        # 표준 구현과 달리 Server 헤더(서버·파이썬 버전)를 내보내지 않고, 모든 응답에 보안 헤더를 붙인다.
        self.log_request(code)
        self.send_response_only(code, message)
        self.send_header("Date", self.date_time_string())
        for name, value in request_guard.security_headers(self):
            self.send_header(name, value)

    def send_body(self, status: int, content_type: str, body: bytes, packed: bytes | None = None,
                  etag: str = "", cache: str = "no-store") -> None:
        """packed(gzip 사본)가 있고 브라우저가 받으면 줄여서 보낸다. 전송량이 5분의 1 안팎으로 준다."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", cache)
        if etag:
            self.send_header("ETag", etag)
        if packed is not None:
            self.send_header("Vary", "Accept-Encoding")
            if self.accepts_gzip():
                body = packed
                self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def accepts_gzip(self) -> bool:
        for item in (self.headers.get("Accept-Encoding") or "").lower().split(","):
            name, _, weight = item.partition(";")
            if name.strip() == "gzip":
                return weight.replace(" ", "") not in {"q=0", "q=0.0", "q=0.00", "q=0.000"}  # q=0은 '받지 않음'이다
        return False

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        # 서류·판정 응답은 압축하지 않는다. 압축된 길이로 내용을 추측하는 공격의 여지를 두지 않는다.
        packed = None
        if len(body) >= 1024 and self.accepts_gzip() and not precontract_routes.private_api(urlsplit(self.path).path):
            packed = gzip.compress(body, 5)
        self.send_body(status, "application/json; charset=utf-8", body, packed)

    def do_OPTIONS(self) -> None:
        # 다른 출처의 사전 요청(preflight)에 허용 헤더를 주지 않는다. 화면과 API는 같은 출처에서만 쓴다.
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def read_json_body(self, max_bytes: int = 64 * 1024) -> dict:
        raw = request_guard.read_body(self, max_bytes)
        # 큰 본문은 base64 파일 하나를 담은 납작한 객체다. 값 수백만 개로 메모리를 부풀리는 요청은 파싱 전에 거른다.
        if len(raw) > AGENT_BODY_BYTES and raw.count(b"{") + raw.count(b"[") + raw.count(b",") > 256:
            raise request_guard.PublicError("JSON 형식 오류")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise request_guard.PublicError("JSON 형식 오류") from None
        if not isinstance(payload, dict):
            raise request_guard.PublicError("JSON 객체 필요")
        return payload

    def do_POST(self) -> None:
        # 경로는 요청 보호기와 같은 urlsplit으로 읽는다. urlparse는 경로 끝의 ';x'를 떼어 내서, 보호기가 모르는 주소
        # ('/api/agent-chat;x')가 같은 기능으로 들어와 기능별 한도를 비켜 갔다.
        parsed = urlsplit(self.path)
        if parsed.path.startswith(precontract_routes.PREFIXES):
            precontract_routes.handle_post(self, parsed.path)
            return
        if parsed.path not in {"/api/jeonse-verdict", "/api/property-feedback", "/api/deposit-priority", "/api/agent-chat"}:
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "지원하지 않는 경로"})
            return
        # 모든 POST는 같은 출처에서 보낸 JSON만 받는다. 다른 사이트의 폼·스크립트가 방문자 대신 보내지 못한다.
        if not precontract_routes.accepts_json(self):
            return
        if parsed.path != "/api/agent-chat":
            try:
                payload = self.read_json_body()
                if parsed.path == "/api/deposit-priority":
                    self.send_json(HTTPStatus.OK, deposit_priority_response(payload))
                elif parsed.path == "/api/jeonse-verdict":
                    owner_token = payload.pop("documentOwnerToken", None)
                    registry_evidence = payload.pop("registryEvidenceId", None)
                    payload = verify_trade_price(validate_jeonse_input(payload))
                    confirmed_prior = evidence = None
                    if owner_token:
                        from document_requests import DocumentRequestError, confirmed_prior as document_prior, confirmed_tax
                        address = (payload.get("property") or {}).get("address", "")
                        try:
                            confirmed_prior = document_prior(owner_token, address)
                            tax_confirmed = confirmed_tax(owner_token, address)
                        except (sqlite3.Error, DocumentRequestError, OSError):
                            # 서류 저장소를 읽지 못하면 선순위·납세 서류 근거 없이 입력값으로만 판정한다(fail closed).
                            confirmed_prior, tax_confirmed = None, False
                        # 국세·지방세 납세증명서를 모두 원문 확인했으면 체납 없음을 서류 근거로 판정한다(주택 유형 무관).
                        # 입력한 체납 '있음'은 서류가 덮지 않는다(위험 쪽 우선).
                        landlord = payload.get("landlord") or {}
                        if tax_confirmed and landlord.get("taxArrears") != "yes":
                            payload["landlord"] = {**landlord, "taxArrears": "no", "taxSource": "submitted"}
                    if registry_evidence:
                        from evidence_store import apply_registry
                        payload, evidence = apply_registry(payload, registry_evidence)
                    key = str(payload.get("key") or "")
                    payload["feedbackCount"] = len(list_feedback(key)) if key else 0
                    result = evaluate_jeonse(payload, confirmed_prior_deposits10k=confirmed_prior)
                    if payload.get("sourceDowngraded"):
                        result["sourceDowngraded"] = payload["sourceDowngraded"]
                    if evidence:
                        result["registryEvidence"] = evidence
                    self.send_json(HTTPStatus.OK, result)
                else:
                    # 실제 있는 단지 키만 받는다(재점검 Astra-17). 매물(listing:) 키는 시연용이라 형식만 본다.
                    # 앞뒤 공백을 지운 뒤 검사한다(" apt:MADEUP"이 단지 검사를 건너뛰던 문제, 재점검 Astra-17).
                    feedback_key = str(payload.get("key") or "").strip()
                    payload["key"] = feedback_key
                    if feedback_key.startswith("apt:"):
                        try:
                            exists = property_detail_response({"id": [feedback_key[4:]]})["detail"].get("id") == feedback_key[4:]
                        except (ValueError, KeyError):
                            exists = False
                        if not exists:
                            raise request_guard.PublicError("존재하지 않는 단지 제보 불가")
                    item = add_feedback(
                        str(payload.get("key") or ""),
                        str(payload.get("category") or ""),
                        str(payload.get("text") or ""),
                        str(payload.get("role") or ""),
                    )
                    self.send_json(HTTPStatus.OK, {"ok": True, "item": item})
            except ValueError as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": request_guard.public_error(exc)})
            except OSError:
                # 제보 저장 등 디스크 오류는 사용자 입력 문제가 아니므로 500으로 알린다(전체 QA Astra-15).
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "서버 저장 실패 · 잠시 후 재시도"})
            except (TypeError, OverflowError, AttributeError, RecursionError) as exc:
                # 검증이 놓친 이상한 형식이라도 연결을 끊지 말고 400으로 알린다.
                self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"요청 형식 오류: {type(exc).__name__}"})
            return

        engine, _ = select_agent_engine()
        if engine is None:
            # 준비 안 된 사유(SDK 설치 안내·내부 주소)는 접속자에게 보이지 않는다. /api/agent-status도 같다.
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": AGENT_UNAVAILABLE})
            return

        try:
            payload = self.read_json_body(AGENT_BODY_BYTES)
            # 열린 리포트의 근거 번호·서류 요청 토큰은 document_status 실행 맥락으로만 넘긴다(모델에게는 보내지 않는다).
            from agent_llm import AGENT_CONTEXT_CHARS, clean_agent_messages, clean_report_state

            messages = clean_agent_messages(payload.get("messages"))
            report_state = clean_report_state(payload.get("reportState"))
            if not request_guard.allow_agent_call(self):
                return
            result = engine.agent_chat(messages, str(payload.get("context") or "")[:AGENT_CONTEXT_CHARS], report_state)
        except ValueError as exc:
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": request_guard.public_error(exc)})
            return
        except Exception as exc:  # noqa: BLE001 - 외부 모델 호출 실패는 JSON 오류로 알리고 화면이 기본 답변으로 넘어간다.
            request_guard.log_failure(self, exc)
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "AI 상담 처리 실패 · 기본 답변 적용"})
            return

        if "availability" in result:  # 엔진이 호출 직전에 준비 안 됨으로 바뀐 경우
            result = {"ok": False, "error": AGENT_UNAVAILABLE}
        self.send_json(HTTPStatus.OK if result.get("ok") else HTTPStatus.SERVICE_UNAVAILABLE, result)

    def do_HEAD(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path.startswith("/api/"):
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        self.serve_static(parsed.path)

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path

        try:
            if path == "/api/property-feedback":
                key = single_value(parse_qs(parsed.query), "key")
                self.send_json(HTTPStatus.OK, {"ok": True, "items": list_feedback(key)})
                return
            if path == "/api/health":
                dataset = load_dataset()
                self.send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "areas": len(dataset["areas"]),
                        "source": runtime_meta(dataset["meta"]),
                        "apartments": apartment_health(),
                        "integrations": integration_status(),
                    },
                )
                return
            if path == "/api/agent-status":
                state = _agent_status(self.server)
                # 화면은 available과 model만 쓴다. 준비 안 된 사유(SDK 설치 안내·내부 주소)는 내보내지 않는다.
                available = bool(state.get("available"))
                self.send_json(HTTPStatus.OK, {"ok": True, "available": available, "backend": state.get("backend", ""),
                                               "model": state.get("model", ""),
                                               "reason": "" if available else AGENT_UNAVAILABLE})
                return
            if path == "/api/areas":
                self.send_json(HTTPStatus.OK, decorate_dataset(load_dataset()))
                return
            if path == "/api/geocode":
                raw = parse_qs(parsed.query)
                location = resolve_location(single_value(raw, "query"), known_locations())
                self.send_json(HTTPStatus.OK, {"ok": True, "location": location, "integrations": credential_status()})
                return
            if path == "/api/location-suggestions":
                self.send_json(HTTPStatus.OK, location_suggestions_response(parse_qs(parsed.query)))
                return
            if path == "/api/commute-route":
                self.send_json(HTTPStatus.OK, commute_route(parse_qs(parsed.query)))
                return
            if path == "/api/apartments":
                if not _APARTMENT_SLOTS.acquire(blocking=False):
                    request_guard.reject(self, HTTPStatus.SERVICE_UNAVAILABLE, "단지 목록 처리 중 · 잠시 후 재시도", 1)
                    return
                try:
                    self.send_json(HTTPStatus.OK, apartments_response(parse_qs(parsed.query)))
                finally:
                    _APARTMENT_SLOTS.release()
                return
            if path == "/api/kakao-soc":
                self.send_json(HTTPStatus.OK, kakao_soc_response(parse_qs(parsed.query)))
                return
            if path == "/api/kakao-safety":
                self.send_json(HTTPStatus.OK, kakao_safety_response(parse_qs(parsed.query)))
                return
            if path == "/api/seoul-air":
                self.send_json(HTTPStatus.OK, seoul_air_response(parse_qs(parsed.query)))
                return
            if path == "/api/public-cctv":
                self.send_json(HTTPStatus.OK, public_cctv_response(parse_qs(parsed.query)))
                return
            if path == "/api/property-detail":
                self.send_json(HTTPStatus.OK, property_detail_response(parse_qs(parsed.query)))
                return
            if path == "/api/property-agent":
                self.send_json(HTTPStatus.OK, property_agent_response(parse_qs(parsed.query)))
                return
            if path == "/api/recommendations":
                query = normalize_query(parse_qs(parsed.query))
                self.send_json(HTTPStatus.OK, recommendations(query))
                return
            if path == "/api/apartment-recommendations":
                query = normalize_query(parse_qs(parsed.query))
                self.send_json(HTTPStatus.OK, apartment_recommendations(query))
                return
            self.serve_static(path)
        except (ValueError, OverflowError) as exc:
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": request_guard.public_error(exc), "integrations": integration_status()})
        except Exception as exc:  # noqa: BLE001 - 예상 못 한 오류는 기록만 하고, 내부 문구는 접속자에게 보이지 않는다.
            request_guard.log_failure(self, exc)
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "서버 오류 · 잠시 후 재시도"})

    def serve_static(self, path: str) -> None:
        if path in {"", "/", "/app", "/app/"}:
            name = "index.html"
        elif path.startswith("/app/"):
            name = unquote(path.removeprefix("/app/"))
        else:
            name = unquote(path.lstrip("/"))

        target = static_target(name)
        if target is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            _, body, packed, etag = static_file(target)
        except OSError:  # 표를 만든 뒤에 지워진 파일
            _static_index.clear()
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        # 파일이 그대로면 본문 없이 304로 답한다. 매번 다시 확인하므로 오래된 파일이 쓰일 일은 없다.
        if self.headers.get("If-None-Match") == etag:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        if len(body) > 100_000 and not request_guard.allow(self, "asset"):
            return
        self.send_body(HTTPStatus.OK, _STATIC_TYPES[target.suffix], body, packed, etag, cache="no-cache")


def _clean_documents(stop):
    from document_requests import purge_expired

    while not stop.is_set():
        try:
            purge_expired()
        except (sqlite3.Error, OSError, ValueError) as exc:
            request_guard.log_failure(None, exc, "document_cleanup_error")
        stop.wait(60)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run MoveValue API and web prototype.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5173)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    server = request_guard.GuardedServer((args.host, args.port), Handler)
    server.quiet = args.quiet
    print(f"MoveValue API listening at http://{args.host}:{args.port}/")
    stop = threading.Event()
    worker = threading.Thread(target=_clean_documents, args=(stop,), daemon=True)
    worker.start()
    try:
        server.serve_forever()
    finally:
        stop.set()
        worker.join(timeout=6)
        server.server_close()


if __name__ == "__main__":
    main()
