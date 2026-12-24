"""Recommendation regressions with no live providers. Run python3 api/test_matching.py."""
import copy
import unittest
from unittest.mock import patch
import movevalue_api as api

AREA = {
    "id": "test", "name": "기준 생활권", "lat": 37.5, "lng": 127,
    "rentMonthly10k": 80, "jeonse10k": 32000,
    "socSummary": {"radiusMeters": 1600, "nearestFacilities": {
        "hospital": {"distanceMeters": 160}, "school": {"distanceMeters": 1280, "name": "서울중학교"},
        "park": {"distanceMeters": 800},
    }},
}


def query(**kwargs):
    return api.normalize_query({k: [str(v)] for k, v in {"budget": 100, **kwargs}.items()})


class MatchingTest(unittest.TestCase):
    @patch.object(api, "search_locations_with_kakao", return_value=[])
    def test_station_fallback_is_scoped_and_usable_without_keys(self, _search):
        for station in ("강남역", "서울역", "공덕역"):
            choices = api.location_suggestions_response({"query": [station]})["suggestions"]
            self.assertTrue(choices[0]["selectable"])
            self.assertIn(station, choices[0]["label"])
            self.assertEqual(choices[0]["source"], "local_station")
            api.validate_destination_scope(choices[0]["label"], choices[0]["address"])
        self.assertTrue(api.seoul_dong_parts("서울시 강남구 역삼동")["ok"])
        self.assertFalse(api.seoul_dong_parts("대전시 서구 둔산동")["ok"])

    def test_transport_changes_weight_and_minutes(self):
        car, bus = query(), query(commuteMode="transit")
        self.assertEqual(bus.weights["commute"], car.weights["commute"] + 5)
        self.assertEqual(sum(bus.weights.values()), 100)
        self.assertLess(api.score_area(AREA, car)["minutes"], api.score_area(AREA, bus)["minutes"])

    def test_missing_evidence_is_not_a_score(self):
        area = {**AREA, "socSummary": {}, "safetyScore": 100}
        result = api.score_area(area, query())
        self.assertIsNone(result["adjusted"]["service"])
        self.assertIsNone(result["adjusted"]["safety"])
        self.assertEqual(result["effectiveWeights"], {"commute": 50, "cost": 50, "service": 0, "safety": 0})
        self.assertIsNone(api.score_area(area, query(commuteWeight=0, costWeight=0))["total"])

    def test_medical_and_education_are_optional(self):
        def service(**kwargs):
            return api.score_area(AREA, query(**kwargs))["adjusted"]["service"]
        self.assertEqual(service(), 55)
        self.assertEqual(service(persona="family"), 62)
        self.assertEqual(service(persona="senior"), 73)
        self.assertLess(service(preferEducation="true"), service())
        self.assertEqual(service(persona="senior", preferMedical="false"), service())

    def test_no_police_or_cctv_proxy(self):
        area = copy.deepcopy(AREA)
        baseline = api.score_area(area, query())
        area.update(safetyScore=1, carbonScore=2, dataReadiness=0,
                    safetyEnvSummary={"counts": {"police": 55, "cctv": 1000}})
        changed = api.score_area(area, query())
        self.assertEqual(changed["adjusted"], baseline["adjusted"])
        self.assertEqual(changed["total"], baseline["total"])

    def test_zero_weights_and_budget(self):
        defaults = query(persona="family", commuteMode="transit")
        zero = query(persona="family", commuteMode="transit", commuteWeight=0, costWeight=0, serviceWeight=0, safetyWeight=0)
        self.assertEqual(zero.weights, defaults.weights)
        self.assertEqual(query(budget=325).budget, 325)
        self.assertEqual(api.score_area(AREA, query(budget=64))["adjusted"]["cost"], 50)
        self.assertEqual(api.score_area(AREA, query(budget=120))["adjusted"]["cost"], 100)

    def test_distant_area_and_unmatched_dong_do_not_substitute_evidence(self):
        home = {"id": "a", "name": "멀리 있는 단지", "lat": 37.65, "lng": 127,
                "district": "강남구", "dong": "역삼동"}
        with patch.object(api, "nearest_living_area", return_value=AREA):
            sparse = api.score_apartment(home, query(), {("다른구", "역삼동"): AREA})
            self.assertIsNone(sparse["matchBudget10k"])
            self.assertIsNone(sparse["adjusted"]["service"])
            self.assertIsNone(sparse["adjusted"]["safety"])
            self.assertEqual(sparse["matchCoverage"], 35)
            self.assertEqual(sparse["socSummary"], {})
            self.assertEqual(sparse["safetyEnvSummary"], {})
            self.assertIsNone(sparse["evidence"]["livingAreaName"])
            nearby = api.score_apartment({**home, "lat": 37.5}, query(), {})
            self.assertEqual(nearby["socSummary"], AREA["socSummary"])
            only_commute = query(costWeight=0, serviceWeight=0, safetyWeight=0)
            self.assertEqual(api.score_apartment(home, only_commute, {})["matchCoverage"], 100)
            matched = api.score_apartment(home, query(), {("강남구", "역삼동"): AREA})
            self.assertEqual(matched["matchBudget10k"], 80)
            self.assertEqual(matched["matchCoverage"], 70)

    def test_missing_price_does_not_outscore_confirmed_price(self):
        complete = api.score_area(AREA, query(budget=20))
        sparse = api.score_area({**AREA, "rentMonthly10k": None}, query(budget=20))
        self.assertGreater(sparse["total"], complete["total"])
        self.assertLess(api.matching_order(complete), api.matching_order(sparse))

    def test_university_is_not_a_child_education_facility(self):
        area = copy.deepcopy(AREA)
        area["socSummary"]["nearestFacilities"]["school"] = {"name": "가상대학교", "distanceMeters": 5}
        self.assertIsNone(api.score_area(area, query())["socCategoryScores"]["education"])
        area["socSummary"]["sampleFacilities"] = [{"category": "school", "name": "예시고등학교", "distanceMeters": 800}]
        self.assertEqual(api.score_area(area, query())["socCategoryScores"]["education"], 50)

    def test_pages_do_not_filter_candidates(self):
        homes = [{"id": str(i), "name": str(i), "lat": 37.5 + 0.001*i, "lng": 127} for i in range(23)]
        with patch.object(api, "load_apartment_dataset", return_value=({"apartments": homes}, "snapshot", "")), \
                patch.object(api, "nearest_living_area", return_value=AREA):
            for weights in ({}, {"costWeight": 100, "commuteWeight": 0, "serviceWeight": 0, "safetyWeight": 0}):
                ids = []
                for offset in (0, 10, 20):
                    response = api.apartment_recommendations(query(limit=10, offset=offset, **weights))
                    self.assertEqual(response["meta"]["totalCandidates"], 23)
                    self.assertEqual(response["meta"]["returned"], min(10, 23-offset))
                    ids.extend(item["id"] for item in response["results"])
                self.assertCountEqual(ids, [a["id"] for a in homes])


if __name__ == "__main__":
    unittest.main()
