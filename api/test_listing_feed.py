import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import listing_feed
import movevalue_api as api
from property_feedback import KEY_PATTERN


class ListingFeedTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "feed.json"
        env = patch.dict(os.environ, FITHOME_LISTINGS_FILE=str(self.path), FITHOME_PHOTO_HOSTS="Pictures.example.org, cdn.example.org")
        env.start()
        self.addCleanup(env.stop)
        today = datetime.now(timezone(timedelta(hours=9))).date()
        self.today = today.isoformat()
        self.yesterday = (today - timedelta(days=1)).isoformat()
        self.tomorrow = (today + timedelta(days=1)).isoformat()
        self.photo = {"url": "https://pictures.example.org/room.jpg", "takenAt": self.yesterday, "caption": "거실"}
        self.entry = {
            "id": "unit-203", "apartmentId": "A100", "status": "active",
            "checkedAt": self.today, "expiresAt": self.tomorrow,
            "title": "전세 2억원", "deposit10k": 20000, "area": 32.1,
            "floorLabel": "3/8층", "direction": "남향", "note": "입주일 협의",
            "broker": {"name": "예시 공인중개사", "phone": "02-000-0000", "regNo": "12345-2021-00001"},
            "photos": [self.photo],
        }

    def write(self, *records):
        self.path.write_text(json.dumps({"items": records}), encoding="utf-8")

    def query(self, apartment="A100"):
        return listing_feed.listings_for(apartment)

    def test_optional_and_invalid_file_are_distinct_and_private(self):
        with patch.dict(os.environ, FITHOME_LISTINGS_FILE=""):
            self.assertEqual(self.query(), {"mode": "unconfigured", "items": []})
        unavailable = {"mode": "unavailable", "items": []}
        self.assertEqual(self.query(), unavailable)
        for malformed in ("{", "[]", "null", '{"items":{}}'):
            self.path.write_text(malformed)
            self.assertEqual(self.query(), unavailable)
        self.write()
        self.assertEqual(self.query(), {"mode": "live", "items": []})
        with patch.object(listing_feed, "ROOT", self.path.parent.resolve()):
            self.assertEqual(self.query(), unavailable)

    def test_stable_scoped_report_keys_and_public_fields_only(self):
        self.write({**self.entry, "private": "hidden", "broker": {**self.entry["broker"], "private": "hidden"}},
                   {**self.entry, "apartmentId": "A200"})
        listing, = self.query()["items"]
        self.assertEqual(listing["photos"], [self.photo])
        self.assertEqual(listing["broker"], self.entry["broker"])
        self.assertNotIn("hidden", str(listing))
        self.assertTrue(listing["id"].startswith("feed-A100-"))
        self.assertRegex("listing:" + listing["id"], KEY_PATTERN)
        self.assertNotEqual(listing["id"], self.query("A200")["items"][0]["id"])
        self.write({**self.entry, "deposit10k": 22000})
        updated, = self.query()["items"]
        self.assertEqual(updated["id"], listing["id"])
        self.assertEqual(updated["deposit10k"], 22000)
        self.write({**self.entry, "status": "withdrawn"})
        self.assertEqual(self.query(), {"mode": "live", "items": []})

    def test_verdict_uses_the_current_listing_address_and_deposit(self):
        self.write(self.entry)
        detail = {"id": "A100", "address": "서울시 예시로 5", "listingFeed": self.query()}
        key = "listing:" + detail["listingFeed"]["items"][0]["id"]
        payload = {"key": key, "property": {"address": detail["address"]}, "deposit10k": 20000}
        with patch.object(api, "property_detail_response", return_value={"detail": detail}):
            self.assertEqual(api.verify_trade_price(payload)["deposit10k"], 20000)
            for overrides in ({"deposit10k": 1}, {"property": {"address": "다른 주소"}}, {"key": key + "a"}):
                with self.assertRaises(ValueError):
                    api.verify_trade_price({**payload, **overrides})
            self.write({**self.entry, "status": "completed"})
            detail["listingFeed"] = self.query()
            with self.assertRaises(ValueError):
                api.verify_trade_price(payload)

    def test_expired_invalid_and_conflicting_rows_fail_closed(self):
        rows = [{"status": "completed"}, {"status": "withdrawn"}, {"checkedAt": self.tomorrow},
                {"checkedAt": self.yesterday, "expiresAt": self.yesterday}, {"expiresAt": "2031-02-29"},
                {"deposit10k": 0}, {"deposit10k": True}, {"deposit10k": 10_000_001}, {"deposit10k": 3.1},
                {"area": -1}, {"area": float("nan")}, {"broker": []}, {"broker": {"name": "중개사"}},
                {"broker": {**self.entry["broker"], "phone": "javascript:test"}}]
        self.write(*[{**self.entry, "id": str(i), **row} for i, row in enumerate(rows)],
                   self.entry, {**self.entry, "status": "withdrawn"}, None,
                   {**self.entry, "id": "valid", "expiresAt": self.today})
        self.assertEqual(len(self.query()["items"]), 1)

    def test_photo_allowlist_and_dates_do_not_remove_valid_listing(self):
        urls = ["http://pictures.example.org/a", "https://pictures.example.org.evil.test/a",
                "https://sub.pictures.example.org/a", "https://evil.test@pictures.example.org/a",
                "https://pictures.example.org:8000/a", "https://evil.test\\@pictures.example.org/a",
                "https://[bad/a", "data:image/png;base64,x"]
        photos = [{**self.photo, "url": url} for url in urls]
        self.write({**self.entry, "photos": [None, *photos, {**self.photo, "takenAt": self.tomorrow}, self.photo]})
        self.assertEqual(self.query()["items"][0]["photos"], [self.photo])
        with patch.dict(os.environ, FITHOME_PHOTO_HOSTS=""):
            self.assertEqual(self.query()["items"][0]["photos"], [])


if __name__ == "__main__":
    unittest.main()
