"""Rebuild the Seoul district snapshot from two official, pinned 2025 CSVs.

Run python3 scripts/build_district_statistics.py [--check]. No API key needed.
For a new year, review the administrative boundaries and police categories first.
Do not substitute Seoul OA-759 (police station address) for incident geography.
"""
import argparse
import csv
import hashlib
import io
import re
from collections import Counter
from pathlib import Path
from urllib.request import urlopen

TARGET = Path(__file__).resolve().parents[1] / "app" / "district-statistics.js"
DOWNLOAD = "https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId={}&fileDetailSn=1"
# 경찰청_범죄 발생 지역별 통계_20251231, 행정안전부_지역별(행정동) 성별 주민등록 인구증감_20251231
POLICE = ("FILE_000000007729840", "a82e8806bd662594f9172a3c790d33b2fa55de1045a8fc703fc697de0c85789b")
RESIDENTS = ("FILE_000000003577230", "e946afb47494eaf2f30c3664da69b1e3d230878312defdc4ad9de2cae49fdc1e")


def read_csv(file_id, digest):
    with urlopen(DOWNLOAD.format(file_id), timeout=30) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected source revision for {file_id}. Review before updating.")
    return list(csv.DictReader(io.StringIO(data.decode("cp949"))))


def aggregate(crimes, residents):
    population = Counter()
    codes = set()
    for row in residents:
        if row["시도명"] != "서울특별시":
            continue
        code = row["행정기관코드"]
        if row["기준연월"] != "2025-12-31" or code in codes or not row["읍면동명"]:
            raise ValueError(f"Unexpected or duplicate resident record for {code}")
        codes.add(code)
        population[row["시군구명"]] += int(row["전체 당월인구수"])
    districts = [key[3:] for key in crimes[0] if key.startswith("서울 ")]
    if len(codes) != 427 or len(districts) != 25 or set(districts) != set(population):
        raise ValueError("The 2025 Seoul district boundaries do not match.")
    categories = {"강력범죄": 8, "절도범죄": 1, "폭력범죄": 8}
    subset = [row for row in crimes if row["범죄대분류"] in categories]
    if Counter(row["범죄대분류"] for row in subset) != categories:
        raise ValueError("Crime categories changed.")
    for district in districts:
        count = sum(int(row[f"서울 {district}"]) for row in subset)
        if count < 0 or population[district] <= 0:
            raise ValueError(f"Invalid statistics for {district}")
        yield f'    "{district}": [{count}, {population[district]}],'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = "\n".join(aggregate(read_csv(*POLICE), read_csv(*RESIDENTS)))
    original = TARGET.read_text(encoding="utf-8")
    updated, matches = re.subn(r"  const rows = \{\n.*?  \};", "  const rows = {\n" + rows + "\n  };",
                               original, flags=re.DOTALL)
    if matches != 1:
        raise ValueError("Snapshot block not found.")
    if args.check:
        if original != updated:
            raise SystemExit("Snapshot differs from pinned CSVs.")
    else:
        TARGET.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
