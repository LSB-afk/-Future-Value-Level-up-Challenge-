"""Key-free public source files used to build the Daejeon datasets.

Every download is cached in data/raw/ (git-ignored). Delete a file there to fetch it again.
"""

from __future__ import annotations

import csv
import http.cookiejar
import io
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterator

RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw" / "daejeon"
CITY = "대전광역시"
USER_AGENT = "housing-dataset-builder/1.0"

DATA_GO_KR = "https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId={}&fileDetailSn=1"
# 파일 ID는 회차마다 바뀐다. 갱신할 때는 설명 페이지에서 최신 ID와 컬럼을 먼저 확인한다.
FILES = {
    # 한국부동산원_공동주택 단지 식별정보_기본정보_20260831 (15106861)
    "complexes.csv": "FILE_000000007644006",
    # 소상공인시장진흥공단_상가(상권)정보_20260930 (15083033)
    "stores.zip": "FILE_000000007751774",
    # 경찰청_전국 지구대 파출소 주소 현황 (15077036)
    "police.csv": "FILE_000000003600631",
}
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_AREA = f'area["name"="{CITY}"]["admin_level"="4"]->.a;'
OVERPASS = {
    "osm-places.json": (
        'nwr(area.a)["name"]["amenity"~"^(school|police)$"];'
        'nwr(area.a)["name"]["leisure"="park"];'
        'nwr(area.a)["name"]["landuse"="residential"];'
        'nwr(area.a)["name"]["building"="apartments"];'
        'nwr(area.a)["name"]["railway"="station"];',
        "out center tags;",
    ),
    "osm-addresses.json": ('nwr(area.a)["addr:housenumber"];', "out center tags;"),
    "osm-roads.json": ('way(area.a)["highway"]["name"];', "out tags geom;"),
}

RTMS = "https://rt.molit.go.kr/pt/xls/"
RENT_YEAR = 2025
# 국토교통부 실거래가 공개시스템의 주택 유형 코드
RENT_KINDS = {"A": "아파트", "B": "연립다세대", "C": "단독다가구", "D": "오피스텔"}


def _save(path: Path, data: bytes, minimum: int) -> Path:
    if len(data) < minimum:
        raise RuntimeError(f"{path.name}: 받은 파일이 너무 작습니다({len(data)} bytes).")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".part")
    partial.write_bytes(data)
    partial.replace(path)
    return path


def _get(url: str, data: bytes | None = None, headers: dict | None = None, opener=None, timeout: int = 900) -> bytes:
    request = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with (opener or urllib.request.build_opener()).open(request, timeout=timeout) as response:
        return response.read()


def data_file(name: str) -> Path:
    path = RAW_DIR / name
    return path if path.exists() else _save(path, _get(DATA_GO_KR.format(FILES[name])), 10_000)


def read_csv(name: str) -> list[dict]:
    data = data_file(name).read_bytes()
    text = data.decode("utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "cp949")
    return list(csv.DictReader(io.StringIO(text)))


def osm(name: str) -> list[dict]:
    """OpenStreetMap 요소(ODbL). 공용 서버라 실패하면 쉬었다가 다시 요청한다."""
    path = RAW_DIR / name
    if not path.exists():
        body, output = OVERPASS[name]
        query = f"[out:json][timeout:120];{OVERPASS_AREA}({body});{output}"
        for attempt in range(4):
            try:
                data = _get(OVERPASS_URL, urllib.parse.urlencode({"data": query}).encode(), {"Accept": "application/json"}, timeout=150)
                json.loads(data)
                break
            except (OSError, ValueError):
                if attempt == 3:
                    raise
                time.sleep(10 * (attempt + 1))
        _save(path, data, 10_000)
    return json.loads(path.read_text(encoding="utf-8"))["elements"]


def position(element: dict) -> tuple[float, float]:
    point = element.get("center") or element
    return float(point["lat"]), float(point["lon"])


def station_points() -> dict[str, tuple[float, float]]:
    """대전 도시철도·철도역 이름과 좌표."""
    points: dict[str, tuple[float, float]] = {}
    for item in osm("osm-places.json"):
        if item["tags"].get("railway") == "station":
            name = item["tags"]["name"]
            points.setdefault(name if name.endswith("역") else name + "역", position(item))
    return points


def rent_rows(kind: str) -> Iterator[dict]:
    """국토교통부 실거래가 공개시스템의 연간 전월세 CSV. 안내문 뒤 'NO' 행부터가 표다."""
    path = RAW_DIR / f"rent-{RENT_YEAR}-{kind}.csv"
    if not path.exists():
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        page = RTMS + "xls.do?mobileAt="
        _get(page, opener=opener)
        form = {
            "srhThingNo": kind, "srhDelngSecd": "2", "srhAddrGbn": "1", "srhLfstsSecd": "1", "sidoNm": CITY,
            **dict.fromkeys(("sggNm", "emdNm", "loadNm", "areaNm", "hsmpNm"), "전체"),
            "srhFromDt": f"{RENT_YEAR}-01-01", "srhToDt": f"{RENT_YEAR}-12-31", "srhSidoCd": "30000",
            **dict.fromkeys(("srhNewRonSecd", "srhSggCd", "srhEmdCd", "srhRoadNm", "srhLoadCd", "srhHsmpCd",
                             "srhArea", "srhFromAmount", "srhToAmount"), ""),
        }
        _save(path, _get(RTMS + "ptXlsCSVDown.do", urllib.parse.urlencode(form).encode(), {"Referer": page}, opener), 10_000)
    lines = path.read_bytes().decode("cp949").splitlines()
    start = next(i for i, line in enumerate(lines) if line.replace('"', "").startswith("NO,"))
    for row in csv.DictReader(lines[start:]):
        if row.get("시군구", "").startswith(CITY):
            yield row


def road_key(address: str) -> tuple[str, str] | None:
    """'대전광역시 서구 둔산남로 9번길 21' → ('서구둔산남로9번길', '21')"""
    match = re.match(rf"\s*{CITY}\s+(\S+구)\s+(.+?(?:로|길))\s*(\d+(?:-\d+)?)(?!\d*번?길)", re.sub(r"\s+", " ", address or ""))
    return (match.group(1) + match.group(2).replace(" ", ""), match.group(3)) if match else None


if __name__ == "__main__":
    assert road_key("대전광역시 서구 둔산남로 9번길 21") == ("서구둔산남로9번길", "21")
    assert road_key("대전광역시 중구  보문로 162번길 22") == ("중구보문로162번길", "22")
    assert road_key("대전광역시 동구 대전로 501") == ("동구대전로", "501")
    assert road_key("대전광역시 유성구 봉명로 7-12 (봉명동)") == ("유성구봉명로", "7-12")
    assert road_key("대전광역시 유성구  원내동 95") is None
    print("public_files self-check OK")
