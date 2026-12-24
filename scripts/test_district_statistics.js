// Run with node --test scripts/test_district_statistics.js. No network required.
const assert = require("node:assert/strict");
const test = require("node:test");
const { apartments } = require("../data/apartments.seoul.snapshot.json");
global.window = {};
require("../app/district-statistics.js");
const { lookup } = window.FitHomeDistrictStats;

test("Seoul snapshot covers 25 districts and reproduces 2025 totals", () => {
  const districts = new Set();
  for (const home of apartments) {
    const row = lookup(home.address, home.district);
    if (home.address.includes(` ${home.district} `)) {
      assert.equal(row?.district, home.district);
    } else {
      assert.equal(row, null, "A conflicting district must not resolve");
    }
    districts.add(home.district);
  }
  assert.equal(districts.size, 25);
  const rows = [...districts].map(district => lookup(district));
  assert.equal(rows.reduce((sum, row) => sum + row.population, 0), 9_299_548);
  assert.equal(rows.reduce((sum, row) => sum + row.count, 0), 75_920);
  assert.equal(lookup("서울시 은평구 통일로 838-21").per100k, 652.8);
  assert.equal(lookup("서울 중구").year, 2025);
});

test("out-of-scope and ambiguous address strings have no statistic", () => {
  assert.equal(lookup("서울특별시 관악구 보라매로3길 29", "동작구"), null);
  for (const input of ["대전광역시 중구", "부산 강서구", "서울", "중구청", "constructor", "", null]) {
    assert.equal(lookup(input), null);
  }
});
