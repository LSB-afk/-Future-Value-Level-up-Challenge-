"""한 문장 → 생활 조건. AI 없이 돈다. Run python3 api/test_life_profile.py."""
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

import life_profile as profile
import movevalue_api as api

PLACES = api.life_places()


def read(text):
    result = profile.extract(text, PLACES)
    return result, {item["key"]: (item["level"], item["limit"]) for item in result["conditions"]}


class LifeProfileTest(unittest.TestCase):
    def test_typical_sentence(self):
        result, found = read("혼자 살고 재택근무를 자주 해요. 월세는 관리비 포함 60만원까지고 편의점은 꼭 가까이 있어야 해요. "
                             "카페는 있으면 좋고 차는 없어요. 밤늦게 퇴근해요.")
        self.assertEqual(found, {"convenience": ("must", 300), "cafe": ("prefer", 300), "maintenance": ("prefer", None),
                                 "workspace": ("prefer", None), "nightReturn": ("prefer", None)})
        self.assertEqual((result["budget"]["mode"], result["budget"]["value10k"], result["budget"]["includesMaintenance"]),
                         ("monthly", 60, True))
        self.assertEqual(result["commuteMode"]["value"], "transit")
        self.assertEqual(result["unread"], [])

    def test_refused_conditions_are_not_added(self):
        for text, keys in (("편의점, 카페, 약국은 필요 없어요.", {"convenience", "cafe", "pharmacy"}),
                           ("소음은 상관없고 주차는 필요 없습니다.", {"noise", "parking"}),
                           ("반려동물은 없어요. 고양이 안 키워요.", {"pet"}), ("병원은 멀어도 돼요", {"medical"})):
            result, found = read(text)
            self.assertEqual((found, {item["key"] for item in result["skipped"]}), ({}, keys), text)

    def test_levels_and_opposites(self):
        self.assertEqual(read("편의점하고 마트가 꼭 가까워야 해요")[1], {"convenience": ("must", 300), "mart": ("must", 500)})
        self.assertEqual(read("편의점은 꼭 필요한 건 아니에요")[1], {"convenience": ("prefer", 300)})
        self.assertEqual(read("마트가 없으면 불편해요")[1], {"mart": ("must", 500)})
        self.assertEqual(read("오래된 집은 싫어요")[1], {"newness": ("prefer", 10)})
        self.assertEqual(read("오래된 집도 괜찮아요")[1], {})

    def test_lookalike_words(self):
        self.assertEqual(set(read("동물병원과 스터디카페가 있으면 좋겠어요")[1]), {"vet", "study"})
        self.assertEqual(set(read("이마트가 가까우면 좋겠어요")[1]), {"bigMart"})
        self.assertEqual(read("스마트홈이면 좋겠어요")[0]["unread"], ["스마트홈이면 좋겠어요"])

    def test_numbers_come_from_the_sentence(self):
        self.assertEqual(read("병원은 도보 10분 안에 꼭 있어야 합니다")[1], {"medical": ("must", 600)})
        self.assertEqual(read("신축이면 좋겠어요. 지은 지 15년 이내")[1], {"newness": ("prefer", 15)})
        self.assertEqual(read("학교가 500m 안에 있어야 해요")[1], {"education": ("must", 500)})
        for text, expected in (("전세 2억 5천까지", ("jeonse", 25000)), ("월세 60~80만원", ("monthly", 80)),
                               ("보증금 1000에 월세 55", ("monthly", 55)), ("전세 말고 월세 60만원", ("monthly", 60))):
            budget = read(text)[0]["budget"]
            self.assertEqual((budget["mode"], budget["value10k"]), expected, text)
        for text in ("월 2회 출근해요", "월급은 250만원이에요", "관리비는 월 10만원 이하", "전세대출 2억 받을 거예요", "5월 60일"):
            self.assertIsNone(read(text)[0]["budget"], text)

    def test_destination_is_a_known_daejeon_place_near_work_words(self):
        for text, address in (("둔산동으로 지하철 타고 출근해요", "대전광역시 서구 둔산동"), ("시청역 근처 회사 다녀요", None),
                              ("충남대에 통학해요", "대전 유성구 봉명동")):
            found = read(text)[0]["destination"]
            self.assertTrue(found, text)
            api.validate_destination_scope(found["label"], found["address"])
            if address:
                self.assertEqual(found["address"], address)
        self.assertIsNone(read("둔산동에서 살고 싶어요")[0]["destination"])
        self.assertIsNone(read("성남으로 출근해요")[0]["destination"])

    def test_no_age_or_gender_condition(self):
        self.assertEqual(read("25살 여자 대학생이에요")[1], {})

    def test_ai_can_only_add_quoted_catalog_items(self):
        text = "무릎이 안 좋아서 오르내리기 힘들어요. 편의점은 필요 없어요."
        answer = {"items": [
            {"key": "elevator", "quote": "무릎이 안 좋아서 오르내리기 힘들어요."},
            {"key": "convenience", "quote": "편의점은"},          # 사용자가 거절한 조건
            {"key": "cafe", "quote": "카페가 가까운 곳"},          # 문장에 없는 근거
            {"key": "gender", "quote": "무릎이"}, "bad", {"key": ["elevator"], "quote": "무릎이"},
        ]}
        engine = SimpleNamespace(extract_json=lambda *_: answer)
        result = api.life_profile_response({"text": text}, engine)
        self.assertEqual([(item["key"], item["level"], item["source"]) for item in result["conditions"]],
                         [("elevator", "prefer", "ai")])
        self.assertEqual((result["engine"], result["unread"]), ("ai", []))

        def broken(*_):
            raise OSError("down")
        for engine in (SimpleNamespace(extract_json=broken), SimpleNamespace(extract_json=lambda *_: ["bad"]), None):
            self.assertEqual(api.life_profile_response({"text": text}, engine)["conditions"], [])

    def test_browser_defaults_match_the_server(self):
        source = (Path(__file__).resolve().parents[1] / "app" / "life-profile.js").read_text(encoding="utf-8")
        found = re.findall(r'\["(\w+)", "([^"]+)", (\d+)\]', source)
        self.assertEqual({key: (label, int(limit)) for key, label, limit in found},
                         {key: (profile.BY_KEY[key]["label"], profile.BY_KEY[key]["limit"]) for key in ("medical", "education", "park")})

    def test_bad_requests(self):
        for value in (None, "", "  ", 3, "가" * 501):
            with self.assertRaises(ValueError):
                profile.clean_text(value)
        for raw in ("cafe", "cafe:must", "cafe:always:300", "noise:must:300", "nope:must:300", "cafe:must:-1", "cafe:must:3:4"):
            with self.assertRaises(ValueError, msg=raw):
                profile.parse_conditions(raw)
        self.assertEqual(profile.parse_conditions("cafe:must:9999")[0]["limit"], 3000)


if __name__ == "__main__":
    unittest.main()
