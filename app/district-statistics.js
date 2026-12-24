// 자치구별 참고 통계. 도보 구간 또는 개별 주택의 안전 점수로 쓰지 않는다.
(() => {
  "use strict";

  // scripts/build_district_statistics.py로 검증·갱신. [연간 발생 건수, 연말 주민등록인구]
  const rows = {
    "종로구": [2709, 137048],
    "중구": [2835, 117805],
    "용산구": [3043, 201894],
    "성동구": [1870, 274606],
    "광진구": [2839, 331167],
    "동대문구": [2926, 346241],
    "중랑구": [2795, 376916],
    "성북구": [1985, 422559],
    "강북구": [2082, 278928],
    "도봉구": [1731, 299899],
    "노원구": [2952, 483541],
    "은평구": [2971, 455137],
    "서대문구": [1912, 300147],
    "마포구": [3918, 357616],
    "양천구": [2990, 425088],
    "강서구": [3674, 549711],
    "구로구": [3178, 383829],
    "금천구": [1640, 223290],
    "영등포구": [4108, 371362],
    "동작구": [2137, 371924],
    "관악구": [3970, 477605],
    "서초구": [3954, 414428],
    "강남구": [5723, 556330],
    "송파구": [4810, 643350],
    "강동구": [3168, 499127],
  };
  const crimeUrl = "https://www.data.go.kr/data/3074462/fileData.do";
  const populationUrl = "https://www.data.go.kr/data/3033254/fileData.do";

  function lookup(addressOrDistrict, expectedDistrict) {
    if (typeof addressOrDistrict !== "string") return null;
    const address = addressOrDistrict.normalize("NFC").trim();
    // 구 이름만 입력한 경우 서울 기준. 다른 도시의 중구·강서구와 혼용하지 않는다.
    const district = address.match(/^서울(?:특별시|시)?\s*([가-힣]+구)(?:\s|$)/)?.[1] || address;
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
