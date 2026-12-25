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
                           ("반려동물은 없어요. 고양이 안 키워요.", {"pet"}), ("병원은 멀어도 돼요", {"medical"}), ("신축은 바라지도 않아요", {"newness"}),
                           ("역세권, 소음, 주차 다 상관없어요", {"station", "noise", "parking"})):
            result, found = read(text)
            self.assertEqual((found, {item["key"] for item in result["skipped"]}), ({}, keys), text)

    def test_levels_and_opposites(self):
        self.assertEqual(read("편의점하고 마트가 꼭 가까워야 해요")[1], {"convenience": ("must", 300), "mart": ("must", 500)})
        self.assertEqual(read("편의점은 꼭 필요한 건 아니에요")[1], {"convenience": ("prefer", 300)})
        self.assertEqual(read("마트가 없으면 불편해요")[1], {"mart": ("must", 500)})
        self.assertEqual(read("병원에 자주 가야 해요")[1], {"medical": ("prefer", 1600)})
        self.assertEqual(read("오래된 집은 싫어요")[1], {"newness": ("prefer", 10)})
        self.assertEqual(read("오래된 집도 괜찮아요")[1], {})

    def test_disliking_the_lack_of_something_means_wanting_it(self):
        for text, key, level in (("마트가 멀면 싫어요", "mart", "prefer"), ("편의점 없는 곳은 싫어요", "convenience", "prefer"),
                                 ("엘리베이터 없는 집은 빼고", "elevator", "prefer"), ("햇빛 안 드는 집은 싫어요", "light", "prefer"),
                                 ("관리비 비싼 곳은 싫어요", "maintenance", "prefer"), ("편의점은 필요 없는 게 아니라 꼭 필요해요", "convenience", "must"),
                                 ("병원만 가까우면 다른 건 상관없어요", "medical", "prefer"), ("마트가 없으면 절대 안 됩니다", "mart", "must"),
                                 ("역이 멀면 안 돼요", "station", "must"), ("층간소음은 없어야 해요", "noise", "must"),
                                 ("마트가 멀지 않았으면 좋겠어요", "mart", "prefer"), ("구축보다 신축이 좋아요", "newness", "prefer")):
            self.assertEqual({k: v[0] for k, v in read(text)[1].items()}, {key: level}, text)

    def test_disliking_a_place_for_a_reason_is_not_a_wish(self):
        for text, key in (("역 근처는 시끄러워서 싫어요", "station"), ("카페 근처는 시끄러워서 싫어요", "cafe"), ("역세권은 비싸서 싫어요", "station"),
                          ("역세권은 비싸서 부담스러워요", "station"), ("새 아파트는 비싸서 싫어요", "newness"), ("병원 근처는 구급차 소리 때문에 싫어요", "medical"),
                          ("오래된 집은 괜찮아요", "newness"), ("구축이라도 관리가 잘 된 집", "newness"), ("구축 위주로 보고 있어요", "newness")):
            result, found = read(text)
            self.assertNotIn(key, found, text)
            self.assertTrue(result["unread"] or result["skipped"], text)

    def test_a_complaint_with_words_in_between_is_still_a_complaint(self):
        for text, key in (("역 근처는 너무 시끄러워서 싫어요", "station"), ("역 근처는 좀 시끄러워서 별로예요", "station"), ("역세권은 너무 시끄러워서 별로예요", "station"),
                          ("역 근처는 너무 시끄러워요", "station"), ("역이 가까우면 시끄러워서 싫어요", "station"), ("역 근처는 밤에 소음이 심해서 싫어요", "station"),
                          ("카페 근처는 밤에 시끄러워서 싫어요", "cafe"), ("카페 많은 동네는 시끄러워서 싫어요", "cafe"), ("공원 옆은 밤에 시끄러워서 싫어요", "park"),
                          ("학교 근처는 너무 시끄러워서 피하고 싶어요", "education"), ("역 근처는 주차 자리가 없어서 싫어요", "station"),
                          ("역 근처는 조용하지 않아서 싫어요", "station"), ("역 근처는 낡은 집이 많아서 싫어요", "station")):
            result, found = read(text)
            self.assertNotIn(key, found, text)
            self.assertEqual(result["unread"], [text], text)
        for text, keys in (("역세권이지만 조용한 곳", {"station", "noise"}), ("역 근처는 좋은데 너무 시끄러운 건 싫어요", {"station", "noise"}),
                           ("역세권 시끄럽지 않은 집", {"station", "noise"}), ("역세권, 시끄러운 곳은 싫어요", {"station", "noise"}),
                           ("역세권, 오래된 집은 싫어요", {"station", "newness"}), ("편의점 없는 동네는 밤길이 무서워서 싫어요", {"convenience", "nightReturn"}),
                           ("조용하지 않은 집은 싫어요", {"noise"}), ("재택이라 카페 근처는 시끄러워서 싫어요", {"workspace", "noise"})):
            self.assertEqual(set(read(text)[1]), keys, text)

    def test_a_second_wish_after_not_needed_is_kept_or_shown(self):
        for text, expected in (("신축이 아니어도 괜찮은데 20년 넘은 구축은 싫어요", {"newness": ("prefer", 20)}),
                               ("역세권 아니어도 되는데 지하철역까지 도보 15분 안이면 돼요", {"station": ("prefer", 900)})):
            self.assertEqual(read(text)[1], expected, text)
        for text, rest in (("신축은 아니어도 되는데 너무 낡은 건 싫어요", "너무 낡은 건 싫어요"), ("역세권은 아니어도 되는데 지하철역이 너무 멀면 싫어요", "지하철역이 너무 멀면 싫어요")):
            result, found = read(text)
            self.assertTrue(found or rest in result["unread"], text)

    def test_disliking_is_not_the_same_as_not_minding(self):
        for text, key in (("시끄러운 동네는 좋아하지 않아요", "noise"), ("오래된 집은 좋지 않아요", "newness"), ("어두운 집은 좋아하지 않아요", "light"),
                          ("계단은 좋지 않아요", "elevator"), ("오래된 집은 좋아하지는 않아요", "newness")):
            self.assertEqual(set(read(text)[1]), {key}, text)
        for text in ("시끄러운 동네도 괜찮아요", "오래된 집은 괜찮아요", "계단도 좋아요"):
            self.assertEqual(read(text)[1], {}, text)

    def test_giving_up_and_crossing_out(self):
        for text, key in (("신축은 포기해도 돼요", "newness"), ("주차는 포기할 수 있어요", "parking"), ("카페 X 편의점 O", "cafe"),
                          ("헬스장은 됐고 공원만 있으면 돼요", "gym"), ("꼭 필요하지 않은 건 카페예요", "cafe"), ("고양이 알레르기가 있어요", "pet")):
            result, found = read(text)
            self.assertNotIn(key, found, text)
            self.assertIn(key, result["blocked"], text)
        self.assertEqual(read("신축은 포기 못 해요")[1], {"newness": ("must", 10)})
        self.assertEqual(read("주차는 포기할 수 없어요")[1], {"parking": ("must", None)})

    def test_current_rent_is_not_the_budget(self):
        for text in ("월세 60 내고 있는데 50 이하로 옮기고 싶어요", "월세 45에 살고 있는데 더 싼 곳으로 가고 싶어요", "월세 60씩 내고 있어요", "월세가 60이었어요", "지금 월세 70이에요",
                     "전세 1억 후반대 찾아요", "전세 2억 중반", "월세 50만원 초반", "반전세 1억에 20", "전세 1억대 후반까지 볼 수 있어요", "월세 50만원대 초반이면 좋겠어요",
                     "전세 1억대로 구하고 싶어요", "월세 60 말고 50까지요"):
            result, _ = read(text)
            self.assertIsNone(result["budget"], text)
            self.assertTrue(result["unread"], text)
        for text, expected in (("지금 전세 2억 정도 찾고 있어요", 20000), ("현재 예산은 월세 60까지예요", 60), ("월세 50에 살고 싶어요", 50), ("월세 50만 내고 싶어요", 50),
                               ("월세 60에 살 집 찾아요", 60), ("월세는 50만원 이하였으면 좋겠어요", 50), ("전세 2억 이하였으면 해요", 20000), ("월세 50 정도였으면 좋겠어요", 50), ("현재 월세 70에서 50 이하로 줄이고 싶어요", 50)):
            self.assertEqual((read(text)[0]["budget"] or {}).get("value10k"), expected, text)
        for text in ("관리비 불포함 월세 60", "월세 60 관리비 미포함"):
            self.assertFalse(read(text)[0]["budget"]["includesMaintenance"], text)

    def test_home_is_not_the_workplace(self):
        for text, place in (("관저동에서 둔산동으로 출근해요", "둔산동"), ("노은역에서 시청역으로 출근해요", "시청"), ("관저동에서 지하철 타고 둔산동으로 출근해요", "둔산동"),
                            ("관저동에 집을 얻어서 둔산동으로 출근할 예정이에요", "둔산동"), ("관저동 집에서 둔산동까지 출근해요", "둔산동"), ("집은 봉명동이고 회사는 갈마동이에요", "갈마동"),
                            ("둔산동에서 일해요", "둔산동")):
            result, _ = read(text)
            self.assertIn(place, result["destination"]["label"], text)
            self.assertNotIn("두 번째 목적지", "".join(result["outside"]), text)
        for text, place in (("관저동에서 둔산동 다녀요", "둔산동"), ("관저동에서 둔산동에 있는 회사로 출근해요", "둔산동"), ("둔산동 말고 봉명동으로 출근해요", "봉명동"), ("직장은 둔산동 말고 봉명동이에요", "봉명동"), ("회사는 둔산동 말고 봉명동으로 다녀요", "봉명동"),
                            ("회사는 둔산동이 아니라 봉명동이에요", "봉명동"),
                            ("둔산동으로 이직해서 집 알아봐요", "둔산동"), ("직장 둔산동 월세 60 이하", "둔산동"), ("회사는 둔산동 전세는 2억", "둔산동"), ("둔산동 방면으로 출퇴근해요", "둔산동")):
            self.assertIn(place, read(text)[0]["destination"]["label"], text)
        for text in ("대전으로 이직해서 둔산동 아파트 알아보는 중이에요", "이직하게 돼서 관저동 월세 알아봐요", "회사 옮겨서 둔산동 쪽으로 찾고 있어요"):
            self.assertIsNone(read(text)[0]["destination"], text)

    def test_a_train_is_not_a_car(self):
        self.assertIsNone(read("기차 타고 서울로 출퇴근해요")[0]["commuteMode"])
        self.assertEqual(read("차 타고 출근해요")[0]["commuteMode"]["value"], "car")

    def test_every_leftover_part_is_shown(self):
        for text, area in (("둔산동 월세 60 이하 찾아요", "지역(둔산동)"), ("회사는 둔산동인데 노은동 쪽에 살고 싶어요", "지역(노은동)"),
                           ("둔산동에서 전세 2억 이하 찾아요", "지역(둔산동)"), ("둔산동에서 가까운 동네로 월세 60 이하 찾아요", "지역(둔산동)"), ("유성구에 전세 2억 이하 신축 있을까요", "지역(유성구)"),
                           ("서구 월세 60 이하 역세권", "지역(서구)"), ("유성온천역 근처 월세 60 이하", "지역(유성온천역)"), ("서구 둔산동 월세 60 이하", "지역(둔산동)"),
                           ("유성 쪽 월세 60 이하", "지역(유성)"), ("도안신도시 전세 3억까지", "지역(도안)")):
            self.assertEqual(read(text)[0]["outside"], [area], text)
        self.assertEqual(read("시청역으로 출근해요")[0]["outside"], [])
        self.assertIn("1층만 아니면 상관없어요", read("월세 50 이하고 1층만 아니면 상관없어요")[0]["unread"])
        self.assertEqual(read("관저동에서 둔산동으로 출근해요")[0]["outside"], [])
        for text, rest in (("편의점 가깝고 엘리베이터 있고 베란다 있는 집", "베란다 있는 집"), ("술집 많은 곳은 피하고 싶고 편의점은 가까웠으면 해요", "술집 많은 곳은 피하고 싶고"),
                           ("언덕 없고 편의점 가까운 집", "언덕 없고"), ("풀옵션이고 역세권이면 좋겠어요", "풀옵션이고"), ("편의점은 가깝고 도로변은 피해주세요", "도로변은 피해주세요")):
            self.assertEqual(read(text)[0]["unread"], [rest], text)
        self.assertEqual(read("25살 대학생이고 혼자 살고 편의점 가까운 집 찾아요")[0]["unread"], [])

    def test_no_worry_about_something_is_a_wish(self):
        for text, key in (("주차 걱정 안 해도 되는 단지면 좋겠어요", "parking"), ("소음 신경 안 쓰이는 집이면 좋겠어요", "noise"), ("관리비 부담 없는 집", "maintenance"),
                          ("층간소음 스트레스 없는 곳", "noise"), ("주차가 불편하지 않았으면 좋겠어요", "parking"), ("관리비가 많이 나오지 않았으면 좋겠어요", "maintenance")):
            result, found = read(text)
            self.assertEqual((set(found), result["skipped"]), ({key}, []), text)
        for text, key in (("주차 걱정 없는 데가 좋아요", "parking"), ("주차 걱정은 안 하고 싶어요", "parking")):
            self.assertEqual(set(read(text)[1]), {key}, text)
        for text, key in (("소음은 신경 안 써요", "noise"), ("주차는 신경 쓰지 않아요", "parking"), ("주차는 신경 안 쓰는데 엘리베이터는 있어야 해요", "parking"),
                          ("소음은 신경 안 쓰는데 채광은 중요해요", "noise"), ("층간소음은 신경 안 쓰는 편인데 채광 좋은 집이면 좋겠어요", "noise"),
                          ("차가 없어서 주차 걱정은 없는데 역은 가까웠으면 해요", "parking"), ("주차는 신경 안 쓰니까 싼 집이면 좋겠어요", "parking")):
            result, found = read(text)
            self.assertNotIn(key, found, text)
            self.assertTrue(result["skipped"] or result["unread"], text)

    def test_minutes_without_a_vehicle_are_walking_minutes(self):
        for text, expected in (("역까지 5분 거리면 좋겠어요", {"station": 300}), ("지하철역 5분 거리", {"station": 300}), ("마트까지 5분이면 좋겠어요", {"mart": 300}),
                               ("집에서 5분 거리 편의점", {"convenience": 300}), ("역에서 10분 이내", {"station": 600}), ("역까지 12분", {"station": 720}), ("학교까지 15분 이내면 좋겠어요", {"education": 900}), ("초등학교 10분 거리", {"education": 600}), ("공원에서 30분씩 뛰어요", {"park": 800}), ("산책 30분 정도 해요", {"park": 800}),
                               ("역까지 버스로 10분", {}), ("차로 5분 거리 마트", {}),
                               ("출퇴근 40분 이내 역세권 월세 60 이하", {"station": 800}), ("통학 20분 이내 편의점 가까운 집", {"convenience": 300}), ("출근 도보 10분 편의점 가까운 집", {"convenience": 300}),
                               ("둔산동에서 30분 거리 편의점 가까운 집", {"convenience": 300}), ("시청 30분 이내 역세권", {"station": 800}), ("역까지 5~10분", {"station": 600}),
                               ("차로 마트까지 10분이면 충분해요", {}), ("버스로 역까지 10분 이내면 좋겠어요", {}), ("자전거로 역까지 10분", {}), ("마트까지 차 타고 10분", {}), ("역에서 5분", {"station": 300}),
                               ("역에서 5분 정도면 좋겠어요", {"station": 300}), ("지하철역에서 5분 정도 거리에 있는 집", {"station": 300}), ("역에서 10분 정도였으면 좋겠어요", {"station": 600}), ("역에서 5분 이하", {"station": 300}),
                               ("버스를 타고 역까지 10분이면 돼요", {}), ("지금 집은 역까지 20분 걸려요", {}),
                               ("지금은 역까지 20분인데 10분 이내면 좋겠어요", {}), ("공원에서 30분 정도 산책해요", {"park": 800}), ("카페에서 40분 정도 공부해요", {"cafe": 300}),
                               ("지하철로 다녀서 역까지 10분 이내", {"station": 600}), ("회사까지 차로 20분이고 마트까지 5분", {"mart": 300}), ("지하철역 10분 이내 편의점 5분 이내", {"station": 600, "convenience": 300}),
                               ("학교에서 500m 이상 떨어지면 좋겠어요", {}), ("역에서 1km 이상 떨어졌으면 좋겠어요", {}), ("역까지 10분 이상 걸려도 괜찮아요", {})):
            self.assertEqual({key: limit for key, (_, limit) in read(text)[1].items()}, expected, text)

    def test_only_and_never_give_up_are_musts(self):
        for text, key in (("역세권 아니면 안 봐요", "station"), ("신축 아니면 안 가요", "newness"), ("역세권만큼은 포기하기 싫어요", "station"), ("주차는 포기하고 싶지 않아요", "parking")):
            self.assertEqual({k: v[0] for k, v in read(text)[1].items()}, {key: "must"}, text)
        for text, key in (("지금 신축 사는데 층간소음이 심해요", "newness"), ("지금은 역 근처 사는데 시끄러워서 이사하려고요", "station"), ("구축도 나쁘지 않아요", "newness"),
                          ("대학병원에서 일하는 간호사예요", "medical"), ("헬스장에서 일해요", "gym")):
            self.assertNotIn(key, read(text)[1], text)
        self.assertEqual(read("지금 사는 집은 편의점이 멀어서 불편해요")[1], {"convenience": ("prefer", 300)})
        self.assertEqual(read("꼭 필요한 것: 역세권, 주차 / 있으면 좋은 것: 카페")[1], {"station": ("must", 800), "cafe": ("prefer", 300), "parking": ("must", None)})

    def test_distances_to_other_places_are_not_borrowed(self):
        for text in ("회사는 걸어서 10분 편의점은 집 앞", "편의점 가까운 곳 회사까지 도보 10분"):
            self.assertEqual(read(text)[1], {"convenience": ("prefer", 300)}, text)
        self.assertEqual((read("마트는 차로 10분 정도면 괜찮아요")[1], read("마트는 차로 10분 정도면 괜찮아요")[0]["unread"]), ({}, ["마트는 차로 10분 정도면 괜찮아요"]))
        self.assertEqual(read("필수: 역세권, 편의점 / 선호: 카페")[1], {"station": ("must", 800), "convenience": ("must", 300), "cafe": ("prefer", 300)})
        self.assertEqual(read("역에서 너무 멀면 안 되고 월세는 50 이하")[1], {"station": ("must", 800)})
        self.assertEqual(read("마트가 도보로 15분 넘게 걸리면 불편해요")[1], {"mart": ("must", 900)})
        for text, key in (("역만 가까우면 돼요", "station"), ("편의점은 멀지만 않으면 돼요", "convenience"), ("원룸 말고 투룸", "layout"), ("관리비 적은 집", "maintenance")):
            result, found = read(text)
            self.assertEqual((set(found), result["skipped"], result["unread"]), ({key}, [], []), text)
        self.assertIn("반지하", read("편의점 가깝고 반지하는 안 돼요")[0]["outside"])
        self.assertIn("1층은 안 돼요", read("편의점 가깝고 1층은 안 돼요")[0]["unread"])

    def test_a_wish_and_a_refusal_in_one_text(self):
        for text in ("마트 가기 힘든 곳은 싫어요. 마트가 가까웠으면 좋겠어요", "마트 앞은 싫지만 마트가 가까웠으면 좋겠어요"):
            self.assertEqual(read(text)[1], {"mart": ("prefer", 500)}, text)
        for text in ("커피를 안 마셔서 카페는 필요 없어요", "산책은 좋아하는데 공원은 멀어도 돼요", "마트는 배달시키니까 없어도 돼요"):
            result, found = read(text)
            self.assertEqual((found, len(result["skipped"])), ({}, 1), text)
        result, found = read("스터디카페가 가까우면 좋고 독서실은 필요 없어요")
        self.assertEqual((set(found), result["unread"]), ({"study"}, ["독서실은 필요 없어요"]))
        self.assertEqual(read("편의점이 가까워야 불안하지 않아요")[1], {"convenience": ("prefer", 300)})

    def test_must_covers_a_whole_list(self):
        for text in ("역세권/편의점/약국 필수", "역세권+편의점+약국 필수", "역세권, 편의점 및 약국 필수", "필수 조건은 역세권과 편의점, 약국입니다", "꼭 있어야 하는 것은 역세권, 편의점, 약국이에요"):
            self.assertEqual(read(text)[1], {"station": ("must", 800), "convenience": ("must", 300), "pharmacy": ("must", 500)}, text)
        self.assertEqual(read("필수는 아니지만 편의점이 있으면 좋아요")[1], {"convenience": ("prefer", 300)})

    def test_must_stays_with_its_own_word(self):
        for text in ("편의점은 꼭 필요한데 카페는 있으면 좋겠어요", "편의점이 꼭 있어야 해요 카페는 있으면 좋고요", "편의점과 카페 중 편의점은 꼭 필요해요"):
            self.assertEqual(read(text)[1], {"convenience": ("must", 300), "cafe": ("prefer", 300)}, text)
        result, found = read("편의점꼭필요 약국필요없음")
        self.assertEqual((found, result["blocked"]), ({"convenience": ("must", 300)}, ["pharmacy"]))
        self.assertEqual({level for level, _ in read("편의점이나 마트 둘 중 하나는 꼭 있어야 해요")[1].values()}, {"prefer"})

    def test_refusals_and_opposites_never_become_conditions(self):
        for text in ("역세권은 아니어도 돼요", "신축 아니어도 돼요", "헬스장은 안 다녀요", "재택 안 해요", "야근이 없어요", "역은 필요 없어요", "엘리베이터 없는 집도 괜찮아요"):
            result, found = read(text)
            self.assertEqual((found, len(result["skipped"]), result["unread"]), ({}, 1, []), text)
        # 반대를 원하는 말은 계산할 수 없다. 못 읽었다고 보여 주고 AI도 넣지 못하게 한다.
        for text in ("편의점에서 500m 이상 떨어진 곳이 좋아요", "편의점은 피하고 싶어요", "오래된 집이 좋아요", "신축보다 구축이 좋아요"):
            result, found = read(text)
            self.assertEqual((found, len(result["blocked"]), result["unread"]), ({}, 1, [text]), text)
        self.assertEqual(set(read("편의점은 피하고 싶어요. 편의점 앞은 시끄러워요")[1]), {"noise"})

    def test_nothing_is_dropped_silently(self):
        result, _ = read("편의점은 꼭 있어야 하고 도서관도 꼭 가까워야 해요")
        self.assertEqual((result["outside"], result["unread"]), (["도서관"], ["도서관도 꼭 가까워야 해요"]))
        self.assertEqual(read("보증금 1000에 월세 50")[0]["outside"], ["보증금"])
        self.assertEqual(read("전세 보증금 2억 5천까지")[0]["outside"], [])
        self.assertEqual(read("월세 50이나 전세 1억")[0]["outside"], ["전세 예산"])
        self.assertIn("봉명동", read("둔산동으로 출근하고 아내는 봉명동으로 출근해요")[0]["outside"][0])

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
        for text, expected in (("월세 300,000원 이하", 30), ("월세 55.5만원", 55.5), ("전세 1.5억 이하", 15000), ("월 300 벌어요. 월세는 60까지", 60),
                               ("용돈은 월 50만원이고 전세 1억 찾아요", 10000), ("전세 2억~3억", 30000), ("전세 1억~1억 5천", 15000),
                               ("월세 50에서 70만원 사이", 70), ("월세 최소 40 최대 70", 70), ("월세 1000에 50", 50), ("월 60만원까지", 60)):
            self.assertEqual(read(text)[0]["budget"]["value10k"], expected, text)
        for text, limit in (("병원이 1.2km 이내", 1200), ("2020년 이후 신축", api.CURRENT_YEAR - 2020), ("2005년 이후 준공", api.CURRENT_YEAR - 2005),
                            ("지은 지 20년 넘은 집은 싫어요", 20), ("2년 계약으로 신축 원해요", 10), ("신축 아파트에서 2년 정도 살 계획이에요", 10),
                            ("회사까지 걸어서 10분 편의점 가까운 곳", 300)):
            self.assertEqual([item[1] for item in read(text)[1].values()], [limit], text)
        self.assertEqual(read("편의점은 도보로 5분 병원은 도보로 20분 안에 있어야 해요")[1], {"convenience": ("prefer", 300), "medical": ("must", 1200)})
        self.assertEqual(read("도보 5분 편의점이랑 도보 10분 병원이 꼭 있어야 해요")[1], {"convenience": ("must", 300), "medical": ("must", 600)})
        for text in ("저는 월 250만원 벌어요", "지금 월세 70 내는데 50으로 줄이고 싶어요", "매달 30만원씩 저축해요", "월 2회 출근해요", "월급은 250만원이에요", "관리비는 월 10만원 이하", "전세대출 2억 받을 거예요", "5월 60일"):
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
        self.assertIn("봉명동", read("둔산동에 살면서 봉명동으로 출근해요")[0]["destination"]["address"])
        self.assertIsNone(read("회사가 세종이라 반석동이 좋아요")[0]["destination"])
        self.assertIsNone(read("예전엔 둔산동으로 출근했는데 지금은 재택해요")[0]["destination"])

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

    def test_ai_never_sets_must_and_cannot_borrow_a_quote(self):
        def ai(text, key, quote):
            answer = SimpleNamespace(extract_json=lambda *_: {"items": [{"key": key, "quote": quote}]})
            return [(item["key"], item["level"]) for item in api.life_profile_response({"text": text}, answer)["conditions"] if item["source"] == "ai"]
        self.assertEqual(ai("약은 반드시 매주 받으러 가야 해요", "pharmacy", "약은 반드시 매주 받으러 가야 해요"), [("pharmacy", "prefer")])
        for text, key, quote in (("도서관이 꼭 가까워야 해요", "study", "도서관이 꼭 가까워야 해요"), ("여자 혼자 살아요", "security", "여자 혼자 살아요"),
                                 ("70대 부모님과 함께 살아요", "elevator", "70대 부모님과 함께 살아요"), ("아이가 셋이에요", "education", "아이가 셋이에요"),
                                 ("편의점은 꼭 있어야 해요", "gym", "해요"), ("이제 역은 별로 필요 없어요", "station", "이제 역은"),
                                 ("편의점은 피하고 싶어요", "convenience", "편의점은 피하고 싶어요")):
            self.assertEqual(ai(text, key, quote), [], text)

    def test_ai_only_sees_what_the_rules_could_not_read(self):
        sent = []

        def answer(_, text, __):
            sent.append(text)
            return {"items": [{"key": "cafe", "quote": "편의점은 꼭 가까워야 해요"}, {"key": "elevator", "quote": "무릎이 안 좋아서 오르내리기 힘들어요."}]}
        result = api.life_profile_response({"text": "편의점은 꼭 가까워야 해요. 무릎이 안 좋아서 오르내리기 힘들어요."}, SimpleNamespace(extract_json=answer))
        self.assertEqual(sent, ["무릎이 안 좋아서 오르내리기 힘들어요"])
        self.assertEqual([(item["key"], item["source"]) for item in result["conditions"]], [("convenience", "rule"), ("elevator", "ai")])
        self.assertEqual(api.life_profile_response({"text": "편의점은 꼭 가까워야 해요."}, SimpleNamespace(extract_json=answer))["engine"], "rules")
        self.assertEqual(len(sent), 1)

    def test_browser_defaults_match_the_server(self):
        source = (Path(__file__).resolve().parents[1] / "app" / "life-profile.js").read_text(encoding="utf-8")
        found = re.findall(r'\["(\w+)", "([^"]+)", (\d+)\]', source)
        self.assertEqual({key: (label, int(limit)) for key, label, limit in found},
                         {key: (profile.BY_KEY[key]["label"], profile.BY_KEY[key]["limit"]) for key in ("medical", "education", "park")})

    def test_long_blanks_do_not_slow_the_reader(self):
        text = profile.clean_text("월세 1" + " " * 200 + "1" + " " * 200 + "1")
        self.assertEqual(text, "월세 1 1 1")

    def test_bad_requests(self):
        for value in (None, "", "  ", 3, "가" * 501, "편의점 \ud800"):
            with self.assertRaises(ValueError):
                profile.clean_text(value)
        for raw in ("cafe", "cafe:must", "cafe:always:300", "noise:must:300", "nope:must:300", "cafe:must:-1", "cafe:must:3:4", "cafe:must:300,cafe:prefer:300"):
            with self.assertRaises(ValueError, msg=raw):
                profile.parse_conditions(raw)
        self.assertEqual(profile.parse_conditions("cafe:must:9999")[0]["limit"], 3000)


if __name__ == "__main__":
    unittest.main()
