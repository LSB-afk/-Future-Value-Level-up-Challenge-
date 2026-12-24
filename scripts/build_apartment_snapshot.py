#!/usr/bin/env python3
"""Build the Daejeon apartment complex snapshot for the map layer. No API key needed.

The register has no coordinates, so each complex is placed with independent public
sources and cross-checked. A complex that cannot be placed is left out, not guessed.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import statistics
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from movevalue_adapters import load_facilities
from public_files import CITY, data_file, osm, position, read_csv, road_key, station_points

OUTPUT_PATH = Path(__file__).resolve().parents[1] / "data" / "apartments.daejeon.snapshot.json"
APARTMENT_KIND = "1"  # 단지종류: 1 아파트, 2 연립, 3 다세대
NAME_ROAD_METERS = 250  # 같은 이름의 OSM 단지는 주소의 도로에서 이 거리 안에 있을 때만 쓴다
AGREEMENT_METERS = 450  # 두 방법의 위치가 이보다 멀면 이름 일치를 버린다
# 상가정보 소분류 → 생활 조건 키(api/life_profile.py의 distance 조건과 같아야 한다)
STORE_KINDS = {"편의점": "convenience", "슈퍼마켓": "mart", "카페": "cafe", "약국": "pharmacy", "동물병원": "vet",
               "세탁소": "laundry", "헬스장": "gym", "독서실/스터디 카페": "study"}
FACILITY_KINDS = {"hospital": "medical", "school": "education", "park": "park"}
MAX_NUMBER_GAP = 20  # 건물번호는 도로 시작점에서 약 10m마다 1씩 커지므로 약 200m 이내만 보간한다


def meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    north = math.radians(a[0] - b[0])
    east = math.radians(a[1] - b[1]) * math.cos(math.radians(a[0]))
    return 6_371_009 * math.hypot(north, east)


def segment_meters(point, start, end) -> float:
    scale = math.cos(math.radians(point[0])) * 111_195
    ax, ay = (start[1] - point[1]) * scale, (start[0] - point[0]) * 111_195
    bx, by = (end[1] - point[1]) * scale, (end[0] - point[0]) * 111_195
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / length)) if length else 0.0
    return math.hypot(ax + t * dx, ay + t * dy)


def center(points) -> tuple[float, float]:
    points = list(points)
    return statistics.median(p[0] for p in points), statistics.median(p[1] for p in points)


def plain_name(name: str) -> str:
    return re.sub(r"아파트|[\s\u200e()·,.\-]", "", name or "").lower()


def store_rows() -> list[dict]:
    with zipfile.ZipFile(data_file("stores.zip")) as archive:
        name = next(item for item in archive.namelist() if "대전" in item)
        return list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig"))))


def places_by_kind(stores: list[dict], locator: Locator) -> dict[str, list[tuple[tuple[float, float], str]]]:
    places = defaultdict(list)
    for row in stores:
        if kind := STORE_KINDS.get(row["상권업종소분류명"]):
            name, branch = row["상호명"].strip(), row["지점명"].strip()
            places[kind].append(((float(row["위도"]), float(row["경도"])), name if branch in name else f"{name} {branch}"))
    for item in load_facilities(stores, locator):
        if kind := FACILITY_KINDS.get(item["category"]):
            places[kind].append(((item["lat"], item["lng"]), item["name"]))
    places["station"] = [(point, name) for name, point in station_points().items()]
    return places


class Locator:
    """주소 → 좌표. 상가정보의 필지·도로명 좌표, OSM 주소·단지명, 건물번호 보간 순으로 본다."""

    def __init__(self, stores: list[dict]):
        self.parcels, self.addresses = defaultdict(set), defaultdict(set)
        for row in stores:
            point = float(row["위도"]), float(row["경도"])
            self.parcels[row["지번코드"].strip()].add(point)
            if key := road_key(row["도로명주소"]):
                self.addresses[key].add(point)
        self.numbers = defaultdict(lambda: defaultdict(set))
        for (road, number), points in self.addresses.items():
            self.numbers[road][int(number.split("-")[0])] |= points
        self.osm_addresses, self.names, self.roads = defaultdict(set), defaultdict(set), defaultdict(list)
        for item in osm("osm-addresses.json"):
            tags = item["tags"]
            if tags.get("addr:street"):
                self.osm_addresses[(tags["addr:street"].replace(" ", ""), tags["addr:housenumber"].strip())].add(position(item))
        for item in osm("osm-places.json"):
            tags, name = item["tags"], plain_name(item["tags"]["name"])
            if (tags.get("landuse") == "residential" or tags.get("building") == "apartments") \
                    and len(name) > 1 and not re.fullmatch(r"[\d동a-z]+", name):
                self.names[name].add(position(item))
        for way in osm("osm-roads.json"):
            line = [(p["lat"], p["lon"]) for p in way["geometry"]]
            self.roads[way["tags"]["name"].replace(" ", "")] += zip(line, line[1:])

    def interpolate(self, key: tuple[str, str]) -> tuple[float, float] | None:
        number = int(key[1].split("-")[0])
        known = {n: center(points) for n, points in self.numbers.get(key[0], {}).items() if abs(n - number) <= MAX_NUMBER_GAP}
        below, above = max((n for n in known if n <= number), default=None), min((n for n in known if n >= number), default=None)
        if below is None or above is None or below == above:
            nearest = below if above is None else above
            return known.get(nearest)
        ratio = (number - below) / (above - below)
        return tuple(a + (b - a) * ratio for a, b in zip(known[below], known[above]))

    def locate(self, address: str, parcel: str = "", names: tuple[str, ...] = ()) -> tuple[tuple[float, float], str] | None:
        """(좌표, 정밀도). building=건물·단지 단위, street=같은 도로 건물번호로 추정(대체로 100m, 최대 약 500m 오차)."""
        key = road_key(address)
        road = re.sub(r"^\S+?구", "", key[0], count=1) if key else ""
        exact = self.parcels.get(parcel) or self.addresses.get(key) or self.osm_addresses.get((road, key[1] if key else ""))
        point = center(exact) if exact else None
        estimate = point or (self.interpolate(key) if key else None)
        named = []
        for candidate in {p for name in names for p in self.names.get(plain_name(name), ())}:
            distance = min((segment_meters(candidate, a, b) for a, b in self.roads.get(road, ())), default=math.inf)
            if distance <= NAME_ROAD_METERS and (estimate is None or meters(candidate, estimate) <= AGREEMENT_METERS):
                named.append((meters(candidate, estimate) if estimate else distance, candidate))
        if named:
            return min(named)[1], "building"
        if point:
            return point, "building"
        return (estimate, "street") if estimate else None


def display_name(row: dict) -> str:
    """실거래 기록과 같은 이름을 쓰되, '아파트'만 빠진 이름은 도로명주소 표기로 보여 준다."""
    name, road_name = row["단지명_공시가격"].strip(), row["단지명_도로명주소"].strip()
    return road_name if road_name and plain_name(road_name) == plain_name(name) else name or road_name


def build() -> dict:
    stores = store_rows()
    locator = Locator(stores)
    places = places_by_kind(stores, locator)
    rows = [row for row in read_csv("complexes.csv")
            if row["주소"].startswith(CITY) and row["단지종류"].strip() == APARTMENT_KIND]
    apartments, missing = [], []
    for row in rows:
        _, district, dong, *lot = row["주소"].split()
        road_address = f"{CITY} {district} {row['도로명주소'].strip()}"
        names = tuple(row[column] for column in ("단지명_공시가격", "단지명_건축물대장", "단지명_도로명주소") if row[column].strip())
        found = locator.locate(road_address, row["필지고유번호"].strip(), names)
        if not found:
            missing.append({"name": display_name(row), "address": road_address, "households": int(row["세대수"] or 0)})
            continue
        (lat, lng), precision = found
        approval = row["사용승인일"].strip()
        apartments.append({
            "id": row["단지고유번호"].strip(),
            "name": display_name(row),
            "category": "아파트",
            "address": road_address,
            "district": district,
            "dong": dong,
            "jibun": lot[0] if lot else "",
            "lat": round(lat, 7),
            "lng": round(lng, 7),
            "coordinatePrecision": precision,
            "households": int(row["세대수"] or 0),
            "buildingCount": int(row["동수"] or 0),
            "approvalDate": approval,
            "approvalYear": int(approval[:4]) if approval[:4].isdigit() else 0,
            # 종류별 가장 가까운 곳 [이름, 직선거리 m]
            "nearby": {kind: [name, round(distance)] for kind, items in places.items()
                       for distance, name in [min((meters((lat, lng), point), name) for point, name in items)]},
        })
    apartments.sort(key=lambda item: (item["district"], item["dong"], item["name"], item["id"]))
    if len({item["id"] for item in apartments}) != len(apartments):
        raise ValueError("단지고유번호가 중복됩니다.")
    return {
        "meta": {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "source": {
                "name": "한국부동산원 공동주택 단지 식별정보",
                "url": "https://www.data.go.kr/data/15106861/fileData.do",
                "edition": "2026-08-31",
            },
            "nearbySources": ["소상공인시장진흥공단 상가(상권)정보 2026-09(편의점·슈퍼마켓·카페·약국·동물병원·세탁소·헬스장·독서실·병원)",
                              "© OpenStreetMap contributors(학교·공원·역)"],
            "coordinateSources": [
                {"name": "소상공인시장진흥공단 상가(상권)정보 2026-09", "url": "https://www.data.go.kr/data/15083033/fileData.do"},
                {"name": "© OpenStreetMap contributors (ODbL)", "url": "https://www.openstreetmap.org/copyright"},
            ],
            "totalRecords": len(rows),
            "recordsWithCoordinates": len(apartments),
            "coordinatePrecision": dict(Counter(item["coordinatePrecision"] for item in apartments)),
            "withoutCoordinates": missing,
            "complete": True,
            "note": ("대전광역시 아파트 단지의 이름·주소·세대수·동수·사용승인일입니다. 원천에 좌표가 없어 같은 필지나 도로명주소의 "
                     "공개 좌표를 붙였고, street는 같은 도로의 건물번호로 추정한 대략 위치입니다. 위치를 찾지 못한 단지는 제외했습니다. "
                     "난방·주차·관리방식은 원천에 없어 비워 둡니다. nearby는 단지 좌표에서 종류별로 가장 가까운 곳까지의 직선거리(m)입니다."),
        },
        "apartments": apartments,
    }


def main() -> None:
    payload = build()
    # 단지 하나를 한 줄로 써서 파일을 줄이고 변경된 단지를 바로 볼 수 있게 한다.
    homes = ",\n".join(json.dumps(item, ensure_ascii=False) for item in payload["apartments"])
    meta_text = json.dumps(payload["meta"], ensure_ascii=False, indent=1)
    OUTPUT_PATH.write_text(f'{{"meta": {meta_text},\n"apartments": [\n{homes}\n]}}\n', encoding="utf-8")
    meta = payload["meta"]
    print(f"wrote {OUTPUT_PATH.name}: {meta['recordsWithCoordinates']:,}/{meta['totalRecords']:,} {meta['coordinatePrecision']}")
    print("no coordinates:", [(item["name"], item["households"]) for item in meta["withoutCoordinates"]])


if __name__ == "__main__":
    main()
