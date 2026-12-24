"""Recommendation regressions with no live providers. Run python3 api/test_matching.py."""
import copy
import unittest
from unittest.mock import patch
import movevalue_api as api
import property_model

AREA = {
    "id": "test", "name": "기준 생활권", "lat": 37.5, "lng": 127,
    "rentMonthly10k": 80, "jeonse10k": 32000,
    "socSummary": {"radiusMeters": 1600, "nearestFacilities": {
        "hospital": {"distanceMeters": 160}, "school": {"distanceMeters": 640, "name": "예시중학교"},
        "park": {"distanceMeters": 400},
    }},
}


def query(**kwargs):
    return api.normalize_query({k: [str(v)] for k, v in {"budget": 100, **kwargs}.items()})


class MatchingTest(unittest.TestCase):
    @patch.object(api, "search_locations_with_kakao", return_value=[])
    def test_station_fallback_is_scoped_and_usable_without_keys(self, _search):
        for station in ("대전역", "시청역", "유성온천역"):
            choices = api.location_suggestions_response({"query": [station]})["suggestions"]
            self.assertTrue(choices[0]["selectable"])
            self.assertIn(station, choices[0]["label"])
            self.assertEqual(choices[0]["source"], "local_station")
            api.validate_destination_scope(choices[0]["label"], choices[0]["address"])
        self.assertTrue(api.daejeon_dong_parts("대전시 서구 둔산동")["ok"])
        self.assertFalse(api.daejeon_dong_parts("부산시 서구 동대신동")["ok"])

    def test_address_parts_on_every_complex(self):
        """'유성구 구암동'의 구, '도안동로'·'변동중로'의 동을 잘못 읽지 않는다. 실제 단지 주소 전체로 확인한다."""
        for home in api.load_apartment_dataset()[0]["apartments"]:
            for text in (f"{home['address']} ({home['dong']})", f"대전 {home['district']} {home['dong']} {home['jibun']}"):
                parts = api.daejeon_dong_parts(text)
                self.assertEqual((parts["district"], parts["dong"]), (home["district"], home["dong"]), text)
            parts = api.daejeon_dong_parts(home["address"])
            self.assertTrue(parts["ok"], home["address"])
            self.assertEqual(parts["dong"], "", home["address"])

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
                "district": "서구", "dong": "둔산동"}
        with patch.object(api, "nearest_living_area", return_value=AREA):
            sparse = api.score_apartment(home, query(), {("다른구", "둔산동"): AREA})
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
            matched = api.score_apartment(home, query(), {("서구", "둔산동"): AREA})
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
        def education():
            return next(item["score"] for item in api.score_area(area, query())["fitItems"] if item["key"] == "education")
        self.assertIsNone(education())
        area["socSummary"]["sampleFacilities"] = [{"category": "school", "name": "예시고등학교", "distanceMeters": 400}]
        self.assertEqual(education(), 50)

    def test_life_conditions_use_each_homes_own_distance(self):
        near = {"id": "n", "name": "가", "lat": 37.5, "lng": 127, "approvalYear": property_model.CURRENT_YEAR - 5,
                "nearby": {"station": ["예시역", 200], "cafe": ["예시카페", 150], "park": ["예시공원", 400]}}
        far = {**near, "id": "f", "name": "나", "nearby": {**near["nearby"], "station": ["먼역", 900]}}
        blank = {**near, "id": "b", "name": "다", "nearby": {}, "approvalYear": 0}
        chosen = query(conditions="station:must:800,cafe:prefer:300,newness:prefer:10")
        with patch.object(api, "load_apartment_dataset", return_value=({"apartments": [blank, far, near]}, "snapshot", "")), \
                patch.object(api, "nearest_living_area", return_value=AREA):
            response = api.apartment_recommendations(chosen)
        first, second, third = response["results"]
        self.assertEqual([first["id"], second["id"], third["id"]], ["n", "b", "f"])  # 맞음, 확인 못 함, 안 맞음 순
        self.assertEqual([item["score"] for item in first["fitItems"]], [75, 50, 50])
        self.assertEqual(first["adjusted"]["service"], 58)
        self.assertEqual(first["adjusted"]["safety"], 50)
        self.assertEqual([item["status"] for item in second["fitItems"]], ["unknown"] * 3)
        self.assertIsNone(second["adjusted"]["service"])
        self.assertEqual((third["mustMissed"], third["fitItems"][0]["status"], third["fitItems"][0]["score"]), (1, "fail", 0))
        self.assertEqual(response["meta"]["mustMatched"], 1)

    def test_every_home_has_the_distances_the_catalog_needs(self):
        needed = {item["key"] for item in api.life_profile.CONDITIONS if item["kind"] == "distance"}
        for home in api.load_apartment_dataset()[0]["apartments"]:
            self.assertEqual(set(home["nearby"]), needed, home["name"])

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

    def test_known_names_resolve_to_their_own_place(self):
        known = api.known_locations()
        expected = {**api.DESTINATIONS, **{item["name"]: item for item in api.load_dataset()["stations"]}}
        for name, place in expected.items():  # 생활권 id·대표역 이름과 겹쳐도 제 위치로 풀려야 한다.
            found = api.resolve_location(name, known)
            self.assertEqual((found["lat"], found["lng"]), (place["lat"], place["lng"]), name)

    def test_missing_source_values_stay_missing(self):
        detail = api.property_detail_response({"id": ["30170100011669"]})["detail"]
        self.assertEqual((detail["parkingCount"], detail["grossFloorAreaM2"], detail["areaOptions"]), (None, None, []))

    def test_detail_prices_use_the_real_median_of_the_home_dong(self):
        areas = api.price_area_index(api.load_dataset()["areas"])
        for home in api.load_apartment_dataset()[0]["apartments"]:
            market = property_model.estimate_market(home, property_model.price_living_area(home))
            self.assertEqual(market["surroundingAverageJeonse10k"], round(areas[(home["district"], home["dong"])]["jeonse10k"]), home["name"])

    def test_monthly_medians_exclude_near_jeonse_contracts(self):
        for area in api.load_dataset()["areas"]:  # 보증금이 월세 240개월치를 넘으면 준전세다.
            self.assertLessEqual(area["deposit10k"], 240 * area["rentMonthly10k"], area["name"])

    def test_suggestions_do_not_turn_other_cities_into_daejeon(self):
        def labels(text):
            return [item["label"] for item in api.hierarchical_local_location_suggestions(text, 5)]
        for text in ("대구 중구 대흥동", "대구 동구 신천동", "부산 동구", "강동구", "서울 중구"):
            self.assertEqual(labels(text), [], text)
        self.assertEqual(labels("대전 서구 둔산동"), ["서구 둔산동"])
        self.assertEqual(labels("대전광역시 동구 천동"), ["동구 천동"])
        self.assertEqual(labels("유성구")[0], "대전시 유성구")
        self.assertIn("서구 둔산동", labels("서구 둔"))


if __name__ == "__main__":
    unittest.main()
