// 자치구별 참고 통계. 도보 구간 또는 개별 주택의 안전 점수로 쓰지 않는다.
(() => {
  "use strict";

  // scripts/build_district_statistics.py로 검증·갱신. [연간 발생 건수, 연말 주민등록인구]
  const rows = {
    "동구": [2226, 218664],
    "중구": [2705, 225645],
    "서구": [4442, 463351],
    "유성구": [2353, 367534],
    "대덕구": [1358, 165535],
  };
  const crimeUrl = "https://www.data.go.kr/data/3074462/fileData.do";
  const populationUrl = "https://www.data.go.kr/data/3033254/fileData.do";

  function lookup(addressOrDistrict, expectedDistrict) {
    if (typeof addressOrDistrict !== "string") return null;
    const address = addressOrDistrict.normalize("NFC").trim();
    // 구 이름만 입력한 경우 대전 기준. 다른 도시의 동구·중구·서구와 혼용하지 않는다.
    const district = address.match(/^대전(?:광역시|시)?\s*([가-힣]+구)(?:\s|$)/)?.[1] || address;
    if (!Object.hasOwn(rows, district)) return null;
    if (expectedDistrict && expectedDistrict !== district) return null;
    const [count, population] = rows[district];
    return {
      district, year: 2025, count, population, per100k: Math.round(count * 1_000_000 / population) / 10,
      crimeUrl, populationUrl,
      definition: "강력·절도·폭력범죄 발생 건수 합계 ÷ 연말 주민등록인구(외국인 제외) × 10만",
    };
  }

  window.FitHomeDistrictStats = Object.freeze({ lookup });
})();
