"""Load a partner's authorized jeonse snapshot without publishing its source file."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))
MAX_BYTES = 8 * 1024 * 1024


def _text(value, limit=120):
    if not isinstance(value, str) or len(value) > limit or not value.isprintable():
        return ""
    return value.strip()


def _date(value):
    try:
        return date.fromisoformat(value) if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", _text(value, 10)) else None
    except ValueError:
        return None


def _photos(rows, hosts, checked):
    if not hosts or not isinstance(rows, list):
        return []
    photos = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        taken = _date(row.get("takenAt"))
        url = _text(row.get("url"), 2048)
        if not taken or taken > checked or "\\" in url or any(c.isspace() for c in url):
            continue
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        # Only plain, exact host names. No wildcard subdomains, credentials or ports.
        if parts.scheme != "https" or parts.netloc.lower() not in hosts or not parts.path:
            continue
        photos.append({"url": url, "takenAt": taken.isoformat(), "caption": _text(row.get("caption"))})
        if len(photos) == 12:
            break
    return sorted(photos, key=lambda photo: photo["takenAt"], reverse=True)


def _listing(row, apartment_id, hosts, today):
    checked, expires = _date(row.get("checkedAt")), _date(row.get("expiresAt"))
    if row.get("status") != "active" or not checked or not expires or not checked <= today <= expires:
        return None
    deposit, area = row.get("deposit10k"), row.get("area")
    if type(deposit) is not int or not 0 < deposit <= 10_000_000:
        return None
    if type(area) not in (int, float) or not 0 < area <= 10_000:
        return None
    broker = row.get("broker")
    if not isinstance(broker, dict):
        return None
    public = {key: _text(broker.get(key)) for key in ("name", "phone", "regNo")}
    if not all(public.values()) or not re.fullmatch(r"0[0-9]{1,3}-?[0-9]{3,4}-?[0-9]{4}", public["phone"]):
        return None
    title = _text(row.get("title"))
    if not title:
        return None
    digest = hashlib.sha256(row["id"].encode()).hexdigest()[:24]
    return {
        "id": f"feed-{apartment_id}-{digest}", "title": title, "deposit10k": deposit, "area": area,
        "floorLabel": _text(row.get("floorLabel"), 30), "direction": _text(row.get("direction"), 30),
        "note": _text(row.get("note"), 300), "checkedAt": checked.isoformat(), "broker": public,
        "photos": _photos(row.get("photos"), hosts, checked),
    }


def listings_for(apartment_id: str) -> dict:
    """Read on each request so withdrawal, expiry and replacement take effect immediately."""
    source = os.environ.get("FITHOME_LISTINGS_FILE", "").strip()
    if not source:
        return {"mode": "unconfigured", "items": []}
    unavailable = {"mode": "unavailable", "items": []}
    try:
        path = Path(source).expanduser().resolve()
        if ROOT in path.parents or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return unavailable
        with path.open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return unavailable
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, OSError, RuntimeError):
        return unavailable
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return unavailable
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", _text(apartment_id, 32)):
        return unavailable
    hosts = {h.strip().lower() for h in os.environ.get("FITHOME_PHOTO_HOSTS", "").split(",")
             if re.fullmatch(r"[A-Za-z0-9.-]+", h.strip())}
    rows = [r for r in data["items"] if isinstance(r, dict) and r.get("apartmentId") == apartment_id
            and _text(r.get("id")) and r["id"] == r["id"].strip()]
    # A withdrawn row and an active row can arrive together. Never guess which is current.
    counts = Counter(r["id"] for r in rows)
    today = datetime.now(KST).date()
    items = [_listing(r, apartment_id, hosts, today) for r in rows if counts[r["id"]] == 1]
    return {"mode": "live", "items": [item for item in items if item]}
