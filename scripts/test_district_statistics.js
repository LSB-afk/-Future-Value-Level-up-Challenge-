// Run with node --test scripts/test_district_statistics.js. No network required.
const assert = require("node:assert/strict");
const test = require("node:test");
const { apartments } = require("../data/apartments.daejeon.snapshot.json");
global.window = {};
require("../app/district-statistics.js");
const { lookup } = window.FitHomeDistrictStats;

test("Daejeon snapshot covers 5 districts and reproduces 2025 totals", () => {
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
  assert.equal(districts.size, 5);
  const rows = [...districts].map(district => lookup(district));
  assert.equal(rows.reduce((sum, row) => sum + row.population, 0), 1_440_729);
  assert.equal(rows.reduce((sum, row) => sum + row.count, 0), 13_084);
  assert.equal(lookup("대전시 서구 청사로 282").per100k, 958.7);
  assert.equal(lookup("대전 중구").year, 2025);
});

test("out-of-scope and ambiguous address strings have no statistic", () => {
  assert.equal(lookup("대전광역시 서구 청사로 282", "유성구"), null);
  for (const input of ["서울특별시 중구", "부산 서구", "대전", "중구청", "constructor", "", null]) {
    assert.equal(lookup(input), null);
  }
});
