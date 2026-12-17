"""Google Places API (New) client: Text Search for scanning, Place Details for re-fetching.

Requesting websiteUri / rating / hours puts calls on the Enterprise SKUs (spec: ~1,000 free
Text Search calls a month, then about $35 per 1,000). Only place IDs are stored; details are
re-fetched and kept in an in-memory cache for DETAILS_CACHE_SECONDS. GOOGLE_PLACES_API_KEY=fake
uses deterministic synthetic businesses so everything runs offline.
"""
from __future__ import annotations

import hashlib
import re
import random
import time

import requests

from . import config

BASE = "https://places.googleapis.com/v1"
FIELDS = ["id", "displayName", "formattedAddress", "postalAddress", "nationalPhoneNumber", "websiteUri",
          "rating", "userRatingCount", "regularOpeningHours", "photos", "googleMapsUri", "primaryType",
          "primaryTypeDisplayName", "businessStatus"]
# 2026-12-09: the name-level fields only (Place Details Pro SKU: 5,000 free calls a month, vs ~1,000 for the full
# Enterprise set above). Emails and admin lists need the name, not the phone, hours or rating; this keeps emails
# going all month instead of stopping when the full calls run out (December's were gone by the 8th).
FIELDS_LITE = ["id", "displayName", "formattedAddress", "postalAddress", "googleMapsUri", "primaryType",
               "primaryTypeDisplayName", "businessStatus"]
# 2026-12-13: Place Details also asks for "reviews" (1-2 short quotes on the preview). That moves the call from the
# Enterprise SKU to Enterprise + Atmosphere: same 1,000 free a month, and PLACES_MONTHLY_CAP_DETAILS (900) stays under it.
# Text Search keeps FIELDS (no reviews). "photos" (the photo names) is in the free IDs-only set.
FIELDS_DETAILS = FIELDS + ["reviews"]
# Content Google says must be fetched fresh, never cached (photo names expire and "cannot be cached"; reviews may
# not be copied and saved). Only page views ask for them (details(live=True)); the in-memory cache never holds them.
LIVE_ONLY = ("photo_refs", "review_quotes")
_CAPS = {"search": "PLACES_MONTHLY_CAP_SEARCH", "details": "PLACES_MONTHLY_CAP_DETAILS",
         "details_lite": "PLACES_MONTHLY_CAP_DETAILS_LITE", "photos": "PLACES_MONTHLY_CAP_PHOTOS"}


class PlacesError(RuntimeError):
    pass


class PlacesCapReached(PlacesError):
    pass


def _count_call(sku: str) -> None:
    """Count one call against this month's free allowance; refuse once the cap is reached. Photos also have a
    per-day budget (PLACES_DAILY_CAP_PHOTOS), counted in the same table under the day ("2026-12-13")."""
    from . import db
    cap = getattr(config, _CAPS[sku])
    month = db.now().strftime("%Y-%m")
    row = db.q1("SELECT n FROM api_calls WHERE month=? AND sku=?", (month, "places_" + sku))
    if row and row["n"] >= cap:
        raise PlacesCapReached(f"Google Places {sku} cap reached for {month} ({cap} calls)")
    if sku == "photos":
        if photos_left_today() <= 0:
            raise PlacesCapReached(f"Google Places photo budget for today is used ({config.PLACES_DAILY_CAP_PHOTOS})")
        db.ex("INSERT INTO api_calls (month, sku, n) VALUES (?,?,1) ON CONFLICT(month, sku) DO UPDATE SET "
              "n=api_calls.n+1", (db.now().strftime("%Y-%m-%d"), "places_photos_day"))
    db.ex("INSERT INTO api_calls (month, sku, n) VALUES (?,?,1) ON CONFLICT(month, sku) DO UPDATE SET n=api_calls.n+1",
          (month, "places_" + sku))


def photos_left_today() -> int:
    """Place Photos calls left today: the smaller of today's budget and what's left of the month's free calls
    (Place Details Photos SKU: 1,000 free a month; 30 a day keeps a 31-day month at 930)."""
    from . import db
    now = db.now()
    day = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='places_photos_day'", (now.strftime("%Y-%m-%d"),))
    month = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='places_photos'", (now.strftime("%Y-%m"),))
    return max(0, min(config.PLACES_DAILY_CAP_PHOTOS - (day["n"] if day else 0),
                      config.PLACES_MONTHLY_CAP_PHOTOS - (month["n"] if month else 0)))


def clean_name(n: str) -> str:
    """Google names sometimes carry stray spacing or punctuation ("Bronx Auto Service ."): tidy, never reword."""
    n = re.sub(r"\s+", " ", n or "").strip()
    n = re.sub(r"\s+[,.;:!?-]+$", "", n)   # "Bronx Auto Service ." -> "Bronx Auto Service" ("Smith Co." stays)
    n = re.sub(r"\s+([,;:])", r"\1", n)
    return n.strip(" ,;:-")


def _photo_refs(p: dict) -> list[dict]:
    """Photo names + the authors Google says must be credited wherever the photo is shown."""
    out = []
    for ph in p.get("photos") or []:
        if not ph.get("name"):
            continue
        out.append({"name": ph["name"], "w": ph.get("widthPx") or 0, "h": ph.get("heightPx") or 0,
                    "credit": [{"name": a.get("displayName", ""), "uri": a.get("uri", "")}
                               for a in ph.get("authorAttributions") or [] if a.get("displayName")]})
    return out


def _reviews(p: dict) -> list[dict]:
    out = []
    for r in p.get("reviews") or []:
        text = ((r.get("originalText") or r.get("text") or {}).get("text") or "").strip()
        a = r.get("authorAttribution") or {}
        if text and a.get("displayName"):
            out.append({"text": text, "author": a["displayName"], "author_uri": a.get("uri", ""),
                        "rating": r.get("rating") or 0, "when": r.get("relativePublishTimeDescription", ""),
                        "lang": ((r.get("originalText") or r.get("text") or {}).get("languageCode") or "")})
    return out


def state_code(state: str | None) -> str:
    """"Missouri" or "MO" -> "MO". Google's administrativeArea holds the full name (seen 2026-12-16)."""
    from .seenplan import STATE_NAMES
    s = (state or "").strip()
    return next((k for k, v in STATE_NAMES.items() if s.lower() in (v.lower(), k.lower())), "DC" if s.lower() == "district of columbia" else s)


def _norm(p: dict) -> dict:
    hours = (p.get("regularOpeningHours") or {}).get("weekdayDescriptions")
    pa = p.get("postalAddress") or {}
    return {
        "place_id": p.get("id"),
        "name": clean_name((p.get("displayName") or {}).get("text", "")),
        "address": p.get("formattedAddress", ""),
        "postal": {"lines": pa.get("addressLines", []), "city": pa.get("locality", ""),
                   "state": state_code(pa.get("administrativeArea")), "zip": pa.get("postalCode", ""),
                   "country": pa.get("regionCode", "US")},
        "phone": p.get("nationalPhoneNumber"),
        "website": p.get("websiteUri"),
        "rating": p.get("rating"),
        "reviews": p.get("userRatingCount") or 0,
        "hours": hours,
        "photos": len(p.get("photos") or []),
        "photo_refs": _photo_refs(p),
        "review_quotes": _reviews(p),
        "maps_uri": p.get("googleMapsUri"),
        "type": p.get("primaryType") or "",
        "type_label": (p.get("primaryTypeDisplayName") or {}).get("text", ""),
        "status": p.get("businessStatus", "OPERATIONAL"),
    }


class Places:
    def __init__(self, key: str):
        self.key = key
        self.calls = 0
        self._cache: dict[str, tuple[float, dict]] = {}

    def _headers(self, mask: str) -> dict:
        return {"X-Goog-Api-Key": self.key, "X-Goog-FieldMask": mask, "Content-Type": "application/json"}

    def text_search(self, query: str, page_size: int = 20) -> list[dict]:
        _count_call("search")
        self.calls += 1
        r = requests.post(f"{BASE}/places:searchText", json={"textQuery": query, "pageSize": page_size},
                          headers=self._headers(",".join("places." + f for f in FIELDS)), timeout=20)
        if r.status_code != 200:
            raise PlacesError(f"searchText {r.status_code}: {r.text[:300]}")
        return [_strip_live(_norm(p)) for p in r.json().get("places", [])]

    def details(self, place_id: str, live: bool = False) -> dict | None:
        """live=True (a page someone is looking at): always a fresh call, with photo names and reviews. Otherwise the
        cached copy is fine, and it never has those (LIVE_ONLY)."""
        hit = self._cache.get(place_id)
        if not live and hit and time.time() - hit[0] < config.DETAILS_CACHE_SECONDS:
            return dict(hit[1])
        _count_call("details")
        self.calls += 1
        r = requests.get(f"{BASE}/places/{place_id}", headers=self._headers(",".join(FIELDS_DETAILS)), timeout=20)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise PlacesError(f"details {r.status_code}: {r.text[:300]}")
        d = _norm(r.json())
        self._cache[place_id] = (time.time(), _strip_live(d))
        return d if live else _strip_live(d)

    def photo_uri(self, name: str, max_w: int = 1200) -> str:
        """A short-lived Google URL for one photo, fetched when someone is looking at the page (never stored). Counts
        against the Place Photos budget; PlacesCapReached when today's or the month's is used up."""
        if not re.fullmatch(r"places/[A-Za-z0-9_-]+/photos/[A-Za-z0-9_-]+", name or ""):
            raise PlacesError("bad photo name")
        _count_call("photos")
        r = requests.get(f"{BASE}/{name}/media", params={"maxWidthPx": max_w, "skipHttpRedirect": "true"},
                         headers={"X-Goog-Api-Key": self.key}, timeout=15)
        if r.status_code != 200:
            raise PlacesError(f"photo {r.status_code}")
        uri = r.json().get("photoUri") or ""
        if not uri.startswith("https://"):
            raise PlacesError("photo: no uri")
        return uri

    def details_lite(self, place_id: str) -> dict | None:
        """Name, address and type only (Pro SKU). Phone, website, rating, reviews and hours come back empty."""
        hit = self._cache.get(place_id)
        if hit and time.time() - hit[0] < config.DETAILS_CACHE_SECONDS:
            return hit[1]
        _count_call("details_lite")
        self.calls += 1
        r = requests.get(f"{BASE}/places/{place_id}", headers=self._headers(",".join(FIELDS_LITE)), timeout=20)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise PlacesError(f"details {r.status_code}: {r.text[:300]}")
        return _strip_live(_norm(r.json()))  # not cached: a later full call for this place must not get the lite copy


def _strip_live(d: dict) -> dict:
    return {**d, **{k: [] for k in LIVE_ONLY}}


class FakePlaces(Places):
    NAMES = {"nail salon": ["Polished", "Glam Nails", "Luxe Nail Bar", "Pink Tips", "Nail Studio"],
             "barber shop": ["Fresh Cuts", "Kingz Barbers", "Sharp Fade", "Classic Chair", "Blade & Co"],
             "auto repair": ["Quick Fix Auto", "Precision Garage", "Bay Auto Care", "Main St Motors", "Wrench Works"],
             "restaurant": ["Casa Sol", "The Corner Table", "Mama's Kitchen", "Harbor Grill", "Bistro 7"]}
    TYPES = {"nail salon": ("nail_salon", "Nail salon"), "barber shop": ("barber_shop", "Barber shop"),
             "auto repair": ("car_repair", "Auto repair shop"), "restaurant": ("restaurant", "Restaurant")}

    def __init__(self):
        super().__init__("fake")

    def _make(self, pid: str, category: str, city: str) -> dict:
        r = random.Random(pid)
        base = self.NAMES.get(category, ["Local Business"])
        t, label = self.TYPES.get(category, ("store", "Store"))
        name = f"{r.choice(base)} {r.choice(['', 'Tampa', 'Westshore', 'Ybor', 'South'])}".strip()
        hours = None if r.random() < 0.35 else [f"{d}: 9:00 AM – 6:00 PM" for d in
                                                 ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]] + ["Sunday: Closed"]
        cty, st = (city.rsplit(" ", 1) + ["FL"])[:2]
        n = r.randint(100, 9999)
        return {"place_id": pid, "name": name, "address": f"{n} Main St, {cty}, {st} 33602, USA",
                "postal": {"lines": [f"{n} Main St"], "city": cty, "state": st, "zip": "33602", "country": "US"},
                "phone": f"(813) 555-{r.randint(1000, 9999)}", "website": None if r.random() < 0.6 else "https://example.com",
                "rating": round(r.uniform(3.2, 4.9), 1), "reviews": r.randint(0, 140), "hours": hours,
                "photos": (k := r.randint(0, 10)), "maps_uri": f"https://maps.google.com/?cid={n}", "type": t,
                "type_label": label, "status": "OPERATIONAL",
                "photo_refs": [{"name": f"places/{pid}/photos/p{i}", "w": 1600, "h": 1200,
                                "credit": [{"name": f"Photographer {i}", "uri": f"https://maps.google.com/maps/contrib/{i}"}]}
                               for i in range(k)],
                "review_quotes": [{"text": "Friendly people and fair prices. They took the time to explain everything.",
                                   "author": "Dana Whitfield", "author_uri": "https://www.google.com/maps/contrib/1",
                                   "rating": 5, "when": "2 weeks ago", "lang": "en"},
                                  {"text": "Great work at a fair price. Very friendly and quick.", "author": "Luis Ortega",
                                   "author_uri": "https://www.google.com/maps/contrib/2", "rating": 5,
                                   "when": "a month ago", "lang": "en"}] if k >= 3 else []}

    def text_search(self, query: str, page_size: int = 20) -> list[dict]:
        self.calls += 1
        cat = next((c for c in self.NAMES if query.lower().startswith(c)), query.split(" ")[0])
        city = query[len(cat):].strip() or "Tampa FL"
        out = []
        for i in range(min(12, page_size)):
            pid = "ChIJ" + hashlib.sha256(f"{query}{i}".encode()).hexdigest()[:23]
            d = _strip_live(self._make(pid, cat, city))
            FAKE_INDEX[pid] = (cat, city)
            out.append(d)
        return out

    def details(self, place_id: str, live: bool = False) -> dict | None:
        self.calls += 1
        if place_id not in FAKE_INDEX:
            from . import db
            row = db.q1("SELECT category, city FROM businesses WHERE place_id=?", (place_id,))
            FAKE_INDEX[place_id] = (row["category"], row["city"]) if row else ("nail salon", "Tampa FL")
        cat, city = FAKE_INDEX[place_id]
        d = self._make(place_id, cat, city)
        return d if live else _strip_live(d)

    def photo_uri(self, name: str, max_w: int = 1200) -> str:
        if not re.fullmatch(r"places/[A-Za-z0-9_-]+/photos/[A-Za-z0-9_-]+", name or ""):
            raise PlacesError("bad photo name")
        _count_call("photos")
        return f"https://lh3.googleusercontent.com/fake/{hashlib.sha1(name.encode()).hexdigest()[:12]}=w{max_w}"

    def details_lite(self, place_id: str) -> dict | None:
        self.lite_calls = getattr(self, "lite_calls", 0) + 1
        d = self.details(place_id)
        self.calls -= 1
        return d and {**d, "phone": None, "website": None, "rating": None, "reviews": 0, "hours": None, "photos": 0,
                      "photo_refs": [], "review_quotes": []}


FAKE_INDEX: dict[str, tuple[str, str]] = {}
_client: Places | None = None


def client() -> Places | None:
    global _client
    key = config.GOOGLE_PLACES_API_KEY
    if not key:
        return None
    if _client is None or _client.key != key:
        _client = FakePlaces() if key.lower() == "fake" else Places(key)
    return _client
