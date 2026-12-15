"""Spec product ads: make a short ad for an online store's own product before asking, then show it to them.

Nikko 2026-12-11: "build the spec ad engine ... but don't do videos as of yet" (the upgraded video maker is being
built and approved in another chat). So this module does everything except draw the video:

1. find    Live online stores, for free: Shopify stores from the Common Crawl index (their *.myshopify.com address
           redirects to their own domain), stores the website scan reads anyway (decent site + online shop), and
           addresses an admin imports. Each store's own public JSON says its country, size and products.
2. read    One store at a time, politely (Shopify rate-limits by IP): its products, its homepage (the product it puts
           first = the hero), its logo, colour and the public contact email on its own pages.
3. plan    A 15-second vertical ad plan from THEIR material only: product title, their photos, short phrases from
           their own description, their price (and their own sale price), their domain. Nothing invented.
4. render  The slot for the video maker (ADS_RENDER_CMD, not set yet). Job folder in, ad.mp4 out; the engine makes
           the poster and the email GIF and hosts all three on reelkix.com/i/ (the email-pictures Pages project).
5. show    /ad/<token>: the ad in a phone, a change box, the buy button (once ADS_PRICE_CENTS is set) and a delete link.
6. email   Like the website pitches (person sender, the ad inside the email, reply to ask for changes). Off until
           ADS_SEND: the wording waits for Nikko's word-for-word OK (product_ad_mockup_v1/Product_Ad_Emails_and_Page_DRAFT_v1.html).

The repo is public: logs and task results carry counts only, never a store, product or address.

Render contract (what the video maker gets and must leave behind):
    <job>/plan.json        the plan below, with "file" set on every image (images/0.jpg ...) and the logo
    <job>/images/N.jpg     their product photos, in the plan's order
    <job>/logo.<ext>       their logo, when their site has one
    <job>/out/ad.mp4       REQUIRED: 1080x1920, ADS_SECONDS long (give or take 1 s), H.264, under 25 MB
    <job>/out/ad_square.mp4, ad_wide.mp4    REQUIRED: 1080x1080 and 1920x1080, same length (delivered after purchase)
    <job>/out/music.txt    REQUIRED: the track and the licence that allows paid ads (kept with the plan)
    <job>/out/poster.jpg, preview.gif       optional (made from ad.mp4 with ffmpeg when missing)
Exit code 0 = done. Anything else, or no out/ad.mp4, = failed (tried again on a later pass, 3 tries at most).
"""
from __future__ import annotations

import hashlib
import html as _html
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import requests

from . import config, db, emailer, sitecheck

log = logging.getLogger("adspec")

CC_INDEX = "https://index.commoncrawl.org"
SHOPIFY_HOSTS = ("myshopify.com", "shopify.com", "shop.app", "shopifycdn.com")
# products ads platforms restrict or where a claim could hurt someone: never made into a spec ad
RESTRICTED = re.compile(r"dentur|dental|medical|prescription|\bcbd\b|\bthc\b|delta.?[89]|kratom|hemp|cannabis|"
                        r"\bvape|e-?cig|nicotine|tobacco|firearm|\bguns?\b|\bammo|holster|weapon|"
                        r"\bsex|erotic|supplement|weight.?loss|diet pill|casino|gambl|crypto|"
                        r"\bpharm|drug|\bpills?\b|alcohol|liquor|spirits|whisk(e)?y|vodka|wine|beer", re.I)
HEADING = re.compile(r"(key )?(features?|details?|description|specifications?|specs|benefits|overview|includes?|"
                     r"what'?s in|how to|why|about|directions|materials?|care)\b", re.I)
NOT_A_PRODUCT = re.compile(r"gift ?card|e-?gift|donation|shipping protection|route protection|package protection|"
                           r"insurance|\btest\b|\bsample\b|deposit|custom order|tip\b|warranty|membership|"
                           r"subscription box", re.I)
# phrases we never put on screen, even in their own words: claims we can't stand behind, logistics, boilerplate
BAD_PHRASE = re.compile(r"https?:|www\.|@|\bship|deliver|return|refund|warrant|guarantee|\bcure|\bheal|\btreat|"
                        r"disease|\bfda\b|clinical|doctor|prescri|medical|warning|caution|ingredient|\bsize|measure|"
                        r"dimension|\bcm\b|\bmm\b|inch|\boz\b|\bml\b|\blbs?\b|click|\bcart\b|checkout|\border|\bbuy\b|"
                        r"\bsku\b|note:|please|copyright|\bpolicy|\bwe\b|\bour\b|\bus\b|\bi\b|\bmy\b|cookie|"
                        r"\bsale\b|discount|coupon|% ?off|(?<!-)\bfree\b", re.I)  # "cruelty-free" is fine
STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
    "connecticut": "CT", "delaware": "DE", "district of columbia": "DC", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY",
    "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH",
    "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
MOODS = [  # product type words -> music mood the video maker picks a track by
    (re.compile(r"fitness|sport|gym|athlet|outdoor|bike|run", re.I), "upbeat"),
    (re.compile(r"skin|beauty|serum|mask|candle|spa|bath|soap|self.?care|wellness|sleep", re.I), "soft"),
    (re.compile(r"coffee|tea|food|snack|sauce|bak|chocolate|spice|kitchen|drink", re.I), "warm"),
    (re.compile(r"kid|baby|toy|pet|dog|cat", re.I), "playful"),
    (re.compile(r"jewel|watch|leather|luxury|fragrance|perfume", re.I), "elegant"),
]


class RateLimited(Exception):
    """The store platform asked us to slow down: stop reading for this pass."""


class Skip(Exception):
    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


# ------------------------------------------------------------------ small state + candidates
def _state(key: str, default=None):
    r = db.q1("SELECT value FROM ad_state WHERE key=?", (key,))
    return json.loads(r["value"]) if r and r["value"] else default


def _set_state(key: str, value) -> None:
    db.ex("INSERT INTO ad_state (key, value, updated_at) VALUES (?,?,?) "
          "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
          (key, json.dumps(value), db.iso()))


def _root(host: str) -> str:
    return (host or "").lower().strip().strip(".").removeprefix("www.")


def add_candidate(host: str, source: str) -> bool:
    host = _root(urlparse(host if "://" in host else "https://" + host).hostname or "")
    if not host or "." not in host or len(host) > 120:
        return False
    if db.q1("SELECT 1 AS x FROM ad_candidates WHERE host=?", (host,)) or \
            db.q1("SELECT 1 AS x FROM ad_brands WHERE domain=?", (host,)):
        return False
    db.ex("INSERT OR IGNORE INTO ad_candidates (host, source, status, created_at) VALUES (?,?,?,?)",
          (host, source, "new", db.iso()))
    return True


def import_hosts(text: str) -> int:
    """Store addresses pasted in the admin page, one per line (or separated by commas/spaces)."""
    return sum(add_candidate(h, "import") for h in re.split(r"[\s,]+", text or "") if h.strip())


def from_scan(site: dict | None) -> bool:
    """The website scan read a decent site (no redesign to pitch) that is also an online shop: a spec-ad prospect.
    Costs nothing extra: the scan already read the page."""
    if not site or site.get("platform") not in ("shopify", "woocommerce"):
        return False
    return add_candidate(site.get("domain") or "", "scan:" + site["platform"])


# ------------------------------------------------------------------ discovery: Common Crawl
_cc_why = ""  # why the index last failed (shown in the pass counts: status code or error name only)


def _cc_get(params: dict, crawl: str, tries: int = 3) -> requests.Response | None:
    global _cc_why
    for i in range(tries):
        try:
            r = requests.get(f"{CC_INDEX}/{crawl}-index", params=params, timeout=45,
                             headers={"User-Agent": sitecheck.UA})
            if r.status_code in (200, 404):  # 404 = no captures on this page
                return r
            _cc_why = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            _cc_why = type(e).__name__
        time.sleep(5 * (i + 1))
    return None


# two-letter domains used by stores anywhere (not a sign of the store's country)
_GENERIC_CC = {"us", "co", "io", "ai", "me", "tv", "ly", "gg", "so", "to", "cc", "fm", "am", "la", "ws", "sh", "vc",
               "xyz"}


def _foreign(host: str) -> bool:
    tld = host.rsplit(".", 1)[-1]
    return len(tld) == 2 and tld not in _GENERIC_CC


def cc_hosts(text: str) -> list[str]:
    """*.myshopify.com addresses whose capture redirected to the store's own domain (= a live store with its own
    domain). The myshopify address is kept: its /meta.json works whatever the store's domain is."""
    out = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        host = (urlparse(row.get("url", "")).hostname or "").lower()
        red = (urlparse(row.get("redirect", "")).hostname or "").lower()
        if not host.endswith(".myshopify.com") or not str(row.get("status", "")).startswith("3") or not red:
            continue
        if red.endswith(SHOPIFY_HOSTS) or red.startswith(("checkout.", "admin.", "account.")):
            continue
        if config.ADS_COUNTRIES == ["US"] and _foreign(red):
            continue  # a country domain (.de, .co.uk ...): not a US store, skip it without a request
        if host not in out:
            out.append(host)
    return out


def discover_cc(pages: int | None = None) -> dict:
    """Read the next Common Crawl index pages of *.myshopify.com captures (newest crawl first, then older ones).
    A busy or odd answer stops the pass on the same page (never skips a crawl); the reason goes in the counts."""
    pages = config.ADS_CC_PAGES_PER_PASS if pages is None else pages
    st = _state("cc_cursor2") or {}
    if not st.get("crawls"):
        try:
            r = requests.get(f"{CC_INDEX}/collinfo.json", timeout=30, headers={"User-Agent": sitecheck.UA})
            crawls = [c["id"] for c in r.json() if str(c.get("id", "")).startswith("CC-MAIN-")]
        except Exception as e:  # noqa: BLE001
            return {"cc": f"index unreachable ({type(e).__name__})"}
        if not crawls:
            return {"cc": f"index list empty (HTTP {r.status_code})"}
        st = {"crawls": crawls[:24], "i": 0, "page": 0, "pages": None}
    added = read = 0
    why = ""
    for _ in range(pages):
        if st["i"] >= len(st["crawls"]):
            why = "every crawl read"
            break
        crawl = st["crawls"][st["i"]]
        if st.get("pages") is None:
            r = _cc_get({"url": "*.myshopify.com", "output": "json", "showNumPages": "true"}, crawl)
            if r is None:
                why = f"index busy ({_cc_why})"
                break
            try:
                st["pages"] = int(r.json()["pages"]) if r.status_code == 200 else 0
            except Exception:  # noqa: BLE001
                why = "index answered with something that isn't a page count"
                break
        if st["page"] >= st["pages"]:
            st.update({"i": st["i"] + 1, "page": 0, "pages": None})
            continue
        r = _cc_get({"url": "*.myshopify.com", "output": "json", "page": str(st["page"]),
                     "fl": "url,redirect,status"}, crawl)
        if r is None:
            why = f"index busy ({_cc_why})"
            break  # same page next pass
        read += 1
        added += sum(add_candidate(h, "commoncrawl") for h in cc_hosts(r.text))
        st["page"] += 1
    _set_state("cc_cursor2", st)
    out = {"cc_pages": read, "cc_added": added}
    if why:
        out["cc"] = why
    return out


# ------------------------------------------------------------------ polite reading of one store
class _Reader:
    """One request at a time, ADS_FETCH_GAP_S apart, robots.txt respected (cached per host), 429 = back off once,
    then stop the pass."""

    def __init__(self, gap: float | None = None):
        self.gap = config.ADS_FETCH_GAP_S if gap is None else gap
        self.last = 0.0
        self.robots: dict[str, robotparser.RobotFileParser | None] = {}
        self.requests = 0

    def _wait(self) -> None:
        pause = self.gap - (time.monotonic() - self.last)
        if pause > 0:
            time.sleep(pause)
        self.last = time.monotonic()

    def _raw(self, url: str, accept: str, max_bytes: int = 3_000_000) -> tuple[str, str, int, str]:
        u = urlparse(url)
        if u.scheme != "https" or not u.hostname or not sitecheck._public_host(u.hostname):
            raise Skip("unreadable")
        for attempt in (0, 1):
            self._wait()
            self.requests += 1
            try:
                with requests.get(url, headers={"User-Agent": sitecheck.UA, "Accept": accept}, timeout=20,
                                  stream=True, allow_redirects=True) as r:
                    fu = urlparse(r.url)
                    if fu.scheme not in ("http", "https") or not fu.hostname or not sitecheck._public_host(fu.hostname):
                        raise Skip("unreadable")
                    if r.status_code == 429:
                        wait = min(int(r.headers.get("retry-after", "30") or 30), 90)
                        if attempt == 0:
                            time.sleep(wait)
                            continue
                        raise RateLimited()
                    body = b""
                    for chunk in r.iter_content(65536):
                        body += chunk
                        if len(body) > max_bytes:
                            break
                    enc = r.encoding if r.encoding and r.encoding.lower() != "iso-8859-1" else "utf-8"
                    return r.url, body.decode(enc, errors="replace"), r.status_code, r.headers.get("x-wp-total", "")
            except requests.RequestException:
                raise Skip("unreadable") from None
        raise RateLimited()

    def allowed(self, url: str) -> bool:
        u = urlparse(url)
        host = u.hostname or ""
        if host not in self.robots:
            rp = robotparser.RobotFileParser()
            try:
                _, txt, status, _ = self._raw(f"https://{host}/robots.txt", "text/plain", 500_000)
                rp.parse(txt.splitlines() if status < 400 else [])
            except Skip:
                rp.parse([])
            self.robots[host] = rp
        rp = self.robots[host]
        return rp is None or rp.can_fetch(sitecheck.UA, url)

    def get(self, url: str, kind: str = "html") -> tuple[str, str, int, str]:
        if not self.allowed(url):
            raise Skip("robots")
        return self._raw(url, "application/json" if kind == "json" else "text/html,*/*;q=0.5")

    def json(self, url: str):
        final, txt, status, total = self.get(url, "json")
        if status >= 400:
            return None, final, total
        try:
            return json.loads(txt), final, total
        except ValueError:
            return None, final, total


# ------------------------------------------------------------------ their words, price, hero product
def _strip_tags(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s or "")
    return _html.unescape(re.sub(r"<[^>]+>", " ", s))


def _clean_phrase(s: str) -> str:
    s = re.sub(r"[☀-➿\U0001F000-\U0001FAFF•●▪✓✔✅*#>|]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -–—:;,.!·")
    return s[:1].upper() + s[1:] if s else s


def words_from(body_html: str, title: str = "", n: int = 4) -> list[str]:
    """Short phrases from their own product description (list items first, then short sentences): what the ad puts
    on screen besides the title and price. Nothing is reworded beyond trimming and a capital first letter."""
    lis = [_strip_tags(x) for x in re.findall(r"(?is)<li[^>]*>(.*?)</li>", body_html or "")]
    rest = _strip_tags(re.sub(r"(?is)<(br|/p|/div|/h\d|/li|/tr)[^>]*>", "\n", body_html or ""))
    sentences = [x for x in re.split(r"(?<=[.!?])\s+|\n+", rest)]
    out: list[str] = []
    seen = {_clean_phrase(title).lower()}
    for raw in lis + sentences:
        s = _clean_phrase(raw)
        words = s.split()
        if not (3 <= len(words) <= 7 and 10 <= len(s) <= 42) or BAD_PHRASE.search(s):
            continue
        if raw.strip().endswith(("?", ":")) or HEADING.match(s):  # a heading or a question, not a selling line
            continue
        if s.isupper() and len(words) > 3:
            continue
        if s.lower() in seen:
            continue
        seen.add(s.lower())
        out.append(s)
        if len(out) >= n:
            break
    return out


def short_title(title: str) -> str:
    """Their product name for the screen: the part before " - " / " | " / "(" (and the next part too when the first is
    one word, "Sardines - Freeze-Dried Treats"), at most 32 characters, cut between words."""
    parts = [x.strip() for x in re.split(r"\s+[-|–—]\s+|\s*\(", title or "") if x.strip()]
    t = parts[0] if parts else ""
    if len(t.split()) == 1 and len(parts) > 1:
        t = f"{t} - {parts[1]}"
    out: list[str] = []
    for w in t.split():
        if len(" ".join(out + [w])) > 32:
            break
        out.append(w)
    return " ".join(out).rstrip(",;:-") or (title or "")[:32]


def money(amount: float, currency: str = "USD") -> str:
    sign = {"USD": "$", "CAD": "$", "AUD": "$", "GBP": "£", "EUR": "€"}.get(currency, "")
    s = f"{amount:,.0f}" if abs(amount - round(amount)) < 0.005 else f"{amount:,.2f}"
    return f"{sign}{s}" if sign else f"{s} {currency}"


def price_text(product: dict) -> str:
    """Their price; "From $20" when the product's options cost different amounts."""
    p = money(product.get("price") or 0, product.get("currency") or "USD")
    return f"From {p}" if product.get("price_from") else p


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def shopify_product(p: dict, domain: str, currency: str) -> dict | None:
    """Their product as the ad needs it, or None if it can't carry an ad (no photo, no price, not a real product)."""
    what = f"{p.get('title', '')} {p.get('product_type', '')}"
    if NOT_A_PRODUCT.search(what) or RESTRICTED.search(what):
        return None
    variants = [v for v in p.get("variants") or [] if v.get("available", True) is not False] or (p.get("variants") or [])
    prices = [_num(v.get("price")) for v in variants if _num(v.get("price")) > 0]
    images = []
    for im in p.get("images") or []:
        src = im.get("src") or ""
        if src.startswith("//"):
            src = "https:" + src
        if src.startswith("https://") and src not in [x["src"] for x in images]:
            images.append({"src": src, "w": im.get("width"), "h": im.get("height")})
    if not prices or not images:
        return None
    price = min(prices)
    cheapest = next(v for v in variants if _num(v.get("price")) == price)
    compare = _num(cheapest.get("compare_at_price"))
    return {"title": (p.get("title") or "").strip(), "short_title": short_title(p.get("title") or ""),
            "handle": p.get("handle") or "", "url": f"https://{domain}/products/{p.get('handle') or ''}",
            "price": price, "price_from": max(prices) > price,
            "compare_at": compare if compare > price else None, "currency": currency,
            "images": images[:8], "words": words_from(p.get("body_html") or "", p.get("title") or ""),
            "product_type": (p.get("product_type") or "")[:60], "updated_at": p.get("updated_at") or ""}


def woo_product(p: dict) -> dict | None:
    what = p.get("name", "") + " " + " ".join(c.get("name", "") for c in p.get("categories") or [])
    if NOT_A_PRODUCT.search(what) or RESTRICTED.search(what) or not p.get("is_purchasable", True):
        return None
    pr = p.get("prices") or {}
    unit = 10 ** int(pr.get("currency_minor_unit", 2) or 0)
    price = _num(pr.get("price")) / unit
    span = pr.get("price_range") or {}
    regular = _num(pr.get("regular_price")) / unit
    images = [{"src": im["src"], "w": None, "h": None} for im in p.get("images") or []
              if str(im.get("src", "")).startswith("https://")]
    if price <= 0 or not images:
        return None
    name = _html.unescape(p.get("name") or "").strip()
    return {"title": name, "short_title": short_title(name), "handle": p.get("slug") or "",
            "url": p.get("permalink") or "", "price": price,
            "price_from": _num(span.get("max_amount")) > _num(span.get("min_amount")), "compare_at": regular if regular > price else None,
            "currency": pr.get("currency_code") or "USD", "images": images[:8],
            "words": words_from((p.get("short_description") or "") + (p.get("description") or ""), name),
            "product_type": ", ".join(c.get("name", "") for c in (p.get("categories") or [])[:2])[:60],
            "updated_at": ""}


def home_order(links: list[tuple[str, str]], base: str) -> list[str]:
    """Product handles in the order their homepage links them (featured products and best sellers come first)."""
    out = []
    for href, _ in links:
        path = urlparse(urljoin(base, href)).path
        m = re.search(r"/products?/([^/?#]+)/?$", path)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def pick_hero(products: list[dict], order: list[str]) -> dict | None:
    """The product their homepage shows first; else the one with the most photos (their most presented product)."""
    if not products:
        return None
    by_handle = {p["handle"]: p for p in products}
    for h in order:
        if h in by_handle:
            return by_handle[h]
    return max(products, key=lambda p: (len(p["images"]), -products.index(p)))


# ------------------------------------------------------------------ the plan
def make_plan(store: dict, product: dict) -> dict:
    """The 15-second vertical ad, scene by scene, from their own material. The video maker follows it; the words on
    screen are exactly these (their title, their phrases, their price, their domain)."""
    secs = config.ADS_SECONDS
    imgs = product["images"]
    words = product.get("words") or []
    cur = product.get("currency") or "USD"
    offer = bool(product.get("compare_at"))
    price = price_text(product)
    was = money(product["compare_at"], cur) if offer else ""
    mood = next((m for rx, m in MOODS if rx.search(f"{product.get('product_type', '')} {product['title']}")), "modern")

    def img(i: int) -> int:
        return i if i < len(imgs) else 0
    f = secs / 15.0  # the scene lengths scale with ADS_SECONDS
    scenes = [
        {"id": "hook", "t0": 0.0, "t1": 2.5, "image": 0, "text": product["short_title"], "motion": "push_in",
         "note": "the product, big and lit, name appears"},
        {"id": "detail_1", "t0": 2.5, "t1": 6.0, "image": img(1), "text": words[0] if words else "",
         "motion": "orbit", "note": "another angle or close-up"},
        {"id": "detail_2", "t0": 6.0, "t1": 9.5, "image": img(2), "text": words[1] if len(words) > 1 else "",
         "motion": "slide", "note": "a detail or the product in use"},
        {"id": "price", "t0": 9.5, "t1": 12.5, "image": 0, "text": price, "was": was, "motion": "spin",
         "note": "their own sale: show the old price crossed out" if offer else "the price, clean"},
        {"id": "end", "t0": 12.5, "t1": 15.0, "image": None, "logo": True, "text": store["name"],
         "sub": store["domain"], "motion": "settle", "note": "logo, store name and where to buy"},
    ]
    for s in scenes:
        s["t0"], s["t1"] = round(s["t0"] * f, 2), round(s["t1"] * f, 2)
    return {
        "version": 1, "style": "offer" if offer else "showcase", "seconds": secs,
        "sizes": [{"name": "vertical", "w": 1080, "h": 1920, "file": "ad.mp4", "required": True},
                  {"name": "square", "w": 1080, "h": 1080, "file": "ad_square.mp4", "required": True},
                  {"name": "wide", "w": 1920, "h": 1080, "file": "ad_wide.mp4", "required": True}],
        "brand": {"name": store["name"], "domain": store["domain"], "logo": store.get("logo"),
                  "color": store.get("color"), "instagram": (store.get("socials") or {}).get("instagram")},
        "product": {k: product.get(k) for k in ("title", "short_title", "url", "price", "compare_at", "currency",
                                                "words", "product_type")},
        "images": [{"src": im["src"], "w": im.get("w"), "h": im.get("h")} for im in imgs[:6]],
        "music": {"mood": mood, "note": "only a track cleared for paid ads; name it and its licence in out/music.txt"},
        "scenes": scenes,
        "rules": ["on-screen words exactly as given (their own words); no other claims",
                  "only their photos for the product; backgrounds and lighting may be added",
                  "their price as given" + (", with 'From' because the product's options differ in price"
                                            if product.get("price_from") else "")
                  + ("; the old price crossed out" if offer else "")],
    }


# ------------------------------------------------------------------ reading one store
def _active(products: list[dict]) -> bool:
    cutoff = db.now() - timedelta(days=config.ADS_ACTIVE_DAYS)
    for p in products:
        try:
            if datetime.fromisoformat((p.get("updated_at") or "").replace("Z", "+00:00")) >= cutoff:
                return True
        except ValueError:
            continue
    return False


def _contact(rd: _Reader, domain: str, home) -> tuple[str | None, str]:
    emails = sitecheck._emails([home], domain)
    if emails:
        return emails[0], "site"
    for path in ("/pages/contact", "/policies/contact-information", "/pages/contact-us", "/contact"):
        try:
            final, txt, status, _ = rd.get(f"https://{domain}{path}")
        except Skip:
            continue
        if status >= 400:
            continue
        emails = sitecheck._emails([sitecheck._parse(final, txt)], domain)
        if emails:
            return emails[0], "site"
    return None, ""


def _taken(domain: str) -> str | None:
    """Already ours in some way: a brand row, a website-pitch business on the same domain, or do-not-contact."""
    if db.q1("SELECT 1 AS x FROM ad_brands WHERE domain=?", (domain,)):
        return "duplicate"
    if db.q1("SELECT 1 AS x FROM businesses WHERE site_url LIKE ?", (f"%{domain}%",)):
        return "website_lane"
    if emailer.is_dnc(None, "ad:" + domain):
        return "dnc"
    return None


def read_store(host: str, source: str = "", rd: _Reader | None = None) -> int:
    """Read one store and save it with its ad plan. Returns the ad_brands id; raises Skip(why) or RateLimited."""
    rd = rd or _Reader()
    if source.endswith("woocommerce"):
        return _read_woo(host, source, rd)
    meta, _, _ = rd.json(f"https://{host}/meta.json")
    if not isinstance(meta, dict) or not meta.get("myshopify_domain"):
        raise Skip("not_shopify")
    country = (meta.get("country") or "").upper()
    if config.ADS_COUNTRIES and country not in config.ADS_COUNTRIES:
        raise Skip("country")
    count = int(meta.get("published_products_count") or 0)
    if not config.ADS_MIN_PRODUCTS <= count <= config.ADS_MAX_PRODUCTS:
        raise Skip("size")
    if RESTRICTED.search(f"{meta.get('name', '')} {meta.get('description', '')}"):
        raise Skip("restricted")
    domain = _root(meta.get("domain") or host)
    why = _taken(domain)
    if why:
        raise Skip(why)
    data, final, _ = rd.json(f"https://{domain}/products.json?limit=100")
    if not isinstance(data, dict) or not data.get("products"):
        raise Skip("no_products")
    if _root(urlparse(final).hostname or "") != domain:  # the domain moved: read under the new name next time
        domain = _root(urlparse(final).hostname or domain)
        if _taken(domain):
            raise Skip("duplicate")
    raw = data["products"]
    if not _active(raw):
        raise Skip("inactive")
    currency = (meta.get("currency") or "USD").upper()
    products = [x for x in (shopify_product(p, domain, currency) for p in raw) if x]
    if not products:
        raise Skip("no_products")
    final, txt, status, _ = rd.get(f"https://{domain}/")
    if status >= 400 or "/password" in urlparse(final).path:
        raise Skip("closed")
    home = sitecheck._parse(final, txt)
    hero = pick_hero(products, home_order(home.links, final))
    email, how = _contact(rd, domain, home)
    if not email:
        raise Skip("no_email")
    store = {"name": (meta.get("name") or domain).strip(), "domain": domain, "platform": "shopify",
             "description": (meta.get("description") or home.meta.get("og:description") or "")[:300],
             "logo": urljoin(final, sitecheck._logo(home)) if sitecheck._logo(home) else None,
             "color": sitecheck._brand_color(home), "socials": sitecheck._socials([home])}
    region = STATES.get((meta.get("province") or "").lower(), "")
    return _save(store, hero, email, how, source, country, region, count)


def _read_woo(host: str, source: str, rd: _Reader) -> int:
    domain = _root(host)
    why = _taken(domain)
    if why:
        raise Skip(why)
    data, _, total = rd.json(f"https://{domain}/wp-json/wc/store/v1/products?per_page=40&orderby=popularity")
    if not isinstance(data, list) or not data:
        raise Skip("no_products")
    count = int(total or len(data))
    if not config.ADS_MIN_PRODUCTS <= count <= config.ADS_MAX_PRODUCTS:
        raise Skip("size")
    products = [x for x in (woo_product(p) for p in data) if x]
    if not products:
        raise Skip("no_products")
    if config.ADS_COUNTRIES == ["US"] and (products[0]["currency"] != "USD" or
                                           re.search(r"\.(ca|uk|au|de|fr|nl|in|nz|ie|es|it)$", domain)):
        raise Skip("country")
    final, txt, status, _ = rd.get(f"https://{domain}/")
    if status >= 400:
        raise Skip("closed")
    home = sitecheck._parse(final, txt)
    hero = products[0]  # the Store API sorted them by sales (orderby=popularity)
    email, how = _contact(rd, domain, home)
    if not email:
        raise Skip("no_email")
    store = {"name": _html.unescape(home.meta.get("og:site_name") or home.title.split("|")[0].split(" - ")[0]).strip()
             or domain, "domain": domain, "platform": "woocommerce",
             "description": (home.meta.get("description") or "")[:300],
             "logo": urljoin(final, sitecheck._logo(home)) if sitecheck._logo(home) else None,
             "color": sitecheck._brand_color(home), "socials": sitecheck._socials([home])}
    return _save(store, hero, email, how, source, "US" if config.ADS_COUNTRIES == ["US"] else "", "", count)


def _save(store: dict, hero: dict, email: str, how: str, source: str, country: str, region: str, count: int) -> int:
    plan = make_plan(store, hero)
    now = db.iso()
    return db.insert("ad_brands", {
        "domain": store["domain"], "token": db.token(), "stage": "planned", "platform": store["platform"],
        "source": source.split(":")[0] or None, "name": store["name"][:120], "country": country or None,
        "region": region or None, "products_count": count, "contact_email": email, "contact_source": how,
        "store_json": db.dumps(store), "product_json": db.dumps(hero), "plan_json": db.dumps(plan),
        "created_at": now, "updated_at": now})


def read_candidates(limit: int | None = None, budget_s: int | None = None) -> dict:
    limit = config.ADS_STORES_PER_PASS if limit is None else limit
    budget_s = config.ADS_FIND_BUDGET_S if budget_s is None else budget_s
    t0, rd = time.monotonic(), _Reader()
    stats: dict[str, int] = {"read": 0, "planned": 0}
    for c in db.q("SELECT * FROM ad_candidates WHERE status='new' ORDER BY created_at LIMIT ?", (limit,)):
        if time.monotonic() - t0 > budget_s:
            break
        stats["read"] += 1
        try:
            read_store(c["host"], c["source"] or "", rd)
            status = "done"
            stats["planned"] += 1
        except Skip as e:
            status = "skip:" + e.why
            stats[e.why] = stats.get(e.why, 0) + 1
        except RateLimited:
            stats["rate_limited"] = 1
            break  # same store next pass
        except Exception as e:  # noqa: BLE001  one odd store never stops the rest
            log.warning("store read failed: %s", type(e).__name__)
            status = "skip:error"
            stats["error"] = stats.get("error", 0) + 1
        db.ex("UPDATE ad_candidates SET status=?, checked_at=? WHERE host=?", (status, db.iso(), c["host"]))
    stats["requests"] = rd.requests
    return stats


def find() -> dict:
    """Scheduler task: top up the candidate list from Common Crawl, then read the next stores."""
    if not config.ADS_FIND:
        return {"skipped": "ADS_FIND off"}
    out: dict = {}
    waiting = db.q1("SELECT COUNT(*) AS n FROM ad_candidates WHERE status='new'")["n"]
    if waiting < config.ADS_CANDIDATES_MAX:
        out.update(discover_cc())
    out.update(read_candidates())
    _set_state("last_find", {**out, "at": db.iso()})
    return out


# ------------------------------------------------------------------ render slot
def _ff(tool: str) -> str | None:
    return shutil.which(tool)


def probe(path: Path) -> dict:
    """Duration and size of a finished video (ffprobe), or {} if ffprobe isn't installed."""
    exe = _ff("ffprobe")
    if not exe:
        return {}
    r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                        "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    try:
        info = json.loads(r.stdout or "{}")
    except ValueError:
        return {}
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"seconds": _num((info.get("format") or {}).get("duration")), "w": v.get("width") or 0,
            "h": v.get("height") or 0, "audio": any(s.get("codec_type") == "audio" for s in info.get("streams", []))}


SIZES = {"ad": (1080, 1920), "ad_square": (1080, 1080), "ad_wide": (1920, 1080)}  # what a buyer gets


def check_video(path: Path, size: tuple[int, int] = SIZES["ad"]) -> str | None:
    """Why this video can't be used, or None if it's what the emails and the page promise."""
    n = path.name
    if not path.exists() or path.stat().st_size < 10_000:
        return f"no {n} (or it is empty)"
    if path.stat().st_size > 25_000_000:
        return f"{n} is over 25 MB"
    info = probe(path)
    if not info:
        return f"{n} can't be checked (no ffprobe here)"
    if (info["w"], info["h"]) != size:
        return f"{n} is {info['w']}x{info['h']} ({size[0]}x{size[1]} expected)"
    if abs(info["seconds"] - config.ADS_SECONDS) > 1:
        return f"{n} is {info['seconds']:.1f} s ({config.ADS_SECONDS} s expected)"
    return None


def check_ad(out: Path) -> str | None:
    """All three sizes, and music we may use in a paid ad: the page sells exactly that."""
    for name, size in SIZES.items():
        why = check_video(out / f"{name}.mp4", size)
        if why:
            return why
    return None if music_used(out) else "no music.txt (the track and the licence that allows paid ads)"


def music_used(out: Path) -> str:
    f = out / "music.txt"
    return f.read_text("utf-8", errors="replace").strip()[:300] if f.exists() else ""


def not_released(path: Path) -> str | None:
    """Why this video may not be used yet (fact check, 2026-12-15), or None. Fails closed: no list = held."""
    try:
        released = json.loads(Path(config.VIDEO_RELEASED_LIST).read_text("utf-8")) if config.VIDEO_RELEASED_LIST else {}
    except (OSError, ValueError):
        released = {}
    return None if hashlib.sha256(path.read_bytes()).hexdigest() in released else \
        "not fact-checked: the video is not on the released list (VIDEO_RELEASED_LIST)"


def stills(mp4: Path, out: Path) -> None:
    """poster.jpg (the page, before it plays) and preview.gif (the email: ~3 s loop, 280 px, under 1 MB)."""
    exe = _ff("ffmpeg")
    if not exe:
        return
    secs = (probe(mp4) or {}).get("seconds") or 15.0
    poster, gif = out / "poster.jpg", out / "preview.gif"
    if not poster.exists():
        subprocess.run([exe, "-y", "-v", "error", "-ss", f"{secs * 0.45:.2f}", "-i", str(mp4), "-frames:v", "1",
                        "-vf", "scale=720:-2", "-q:v", "4", str(poster)], timeout=120)
    if not gif.exists():
        for fps, width in ((10, 280), (8, 240), (6, 200)):
            subprocess.run([exe, "-y", "-v", "error", "-ss", f"{max(secs * 0.1, 0):.2f}", "-t", "3", "-i", str(mp4),
                            "-vf", f"fps={fps},scale={width}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96"
                                   f"[p];[b][p]paletteuse", "-loop", "0", str(gif)], timeout=180)
            if gif.exists() and gif.stat().st_size <= 1_000_000:
                break


def make_job(b, dest: Path) -> Path:
    """The job folder the video maker reads (see the contract at the top)."""
    plan = json.loads(b["plan_json"])
    (dest / "images").mkdir(parents=True, exist_ok=True)
    (dest / "out").mkdir(exist_ok=True)
    kept = []
    for i, im in enumerate(plan["images"]):
        data = sitecheck.fetch_image(im["src"], 8_000_000)
        if data:
            name = f"images/{len(kept)}.jpg"
            (dest / name).write_bytes(data)
            kept.append({**im, "file": name})
    if not kept:
        raise Skip("no photos could be downloaded")
    old_to_new = {i: n for n, i in enumerate(i for i, im in enumerate(plan["images"])
                                             if im["src"] in {k["src"] for k in kept})}
    for s in plan["scenes"]:
        if s.get("image") is not None:
            s["image"] = old_to_new.get(s["image"], 0)
    plan["images"] = kept
    logo = plan["brand"].get("logo")
    if logo:
        data = sitecheck.fetch_image(logo, 2_000_000)
        if data:
            ext = (re.search(r"\.(png|jpe?g|svg|webp)(\?|$)", logo.lower()) or [None, "png"])[1]
            (dest / f"logo.{ext}").write_bytes(data)
            plan["brand"]["logo_file"] = f"logo.{ext}"
    (dest / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    return dest


def _run_cmd(cmd: str, job: Path) -> tuple[int, str]:
    args = shlex.split(cmd, posix=os.name != "nt")
    if os.name == "nt":  # Windows-style split keeps the quotes around "C:\Program Files\..." paths
        args = [a[1:-1] if len(a) > 1 and a[0] == a[-1] == '"' else a for a in args]
    args = [a.replace("{job}", str(job)) for a in args] if any("{job}" in a for a in args) else args + [str(job)]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=config.ADS_RENDER_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except OSError as e:
        return 127, type(e).__name__
    return r.returncode, (r.stderr or r.stdout or "")[-300:]


def publish(b, out: Path) -> dict[str, bytes]:
    """Host the finished ad on reelkix.com/i/ (video, poster, email GIF, extra sizes) and mark it rendered."""
    from . import emailshots
    key = emailshots.key_for(b["token"], "ad1")
    files = {f"/i/{key}.mp4": (out / "ad.mp4").read_bytes()}
    for src, ext in (("poster.jpg", "jpg"), ("preview.gif", "gif")):
        if (out / src).exists():
            files[f"/i/{key}.{ext}"] = (out / src).read_bytes()
    for extra in ("ad_square", "ad_wide"):
        p = out / f"{extra}.mp4"
        if p.exists() and p.stat().st_size <= 25_000_000:
            files[f"/i/{emailshots.key_for(b['token'], extra)}.mp4"] = p.read_bytes()
    emailshots.deploy(files)
    plan = json.loads(b["plan_json"] or "{}")
    plan.setdefault("music", {})["used"] = music_used(out)
    for path, body in files.items():
        db.ex("INSERT INTO shot_files (path, hash, ad_brand_id, created_at) VALUES (?,?,?,?) "
              "ON CONFLICT(path) DO UPDATE SET hash=excluded.hash, ad_brand_id=excluded.ad_brand_id",
              (path, emailshots.file_hash(body, path.rsplit(".", 1)[-1]), b["id"], db.iso()))
    db.update("ad_brands", b["id"], {"video_key": key, "rendered_at": db.iso(), "render_error": None,
                                     "plan_json": json.dumps(plan),
                                     "stage": "rendered", "updated_at": db.iso()})
    return files


def render_pending(cmd: str | None = None, limit: int | None = None, upload: bool = True) -> dict:
    """The render slot: each planned ad -> job folder -> the video maker -> checks -> hosted. Runs on the scheduler
    once ADS_RENDER_CMD is set, or by hand: python -m creator_audit ads-render --cmd "..." (needs DATABASE_URL and
    the Cloudflare secrets wherever it runs)."""
    cmd = cmd if cmd is not None else config.ADS_RENDER_CMD
    if not cmd:
        return {"skipped": "no video maker yet (ADS_RENDER_CMD)"}
    if upload and not (config.CLOUDFLARE_API_TOKEN and config.CLOUDFLARE_ACCOUNT_ID):
        return {"skipped": "Cloudflare secrets missing (the videos are hosted on reelkix.com/i/)"}
    limit = config.ADS_RENDER_PER_PASS if limit is None else limit
    stats = {"rendered": 0, "failed": 0}
    # plans from before 2026-12-15 don't know whether the price is a "From" price: not made until the store is read again
    rows = db.q("SELECT * FROM ad_brands WHERE stage='planned' AND video_key IS NULL AND render_attempts < 3 "
                "AND product_json LIKE ? ORDER BY created_at LIMIT ?", ('%"price_from"%', limit))
    for b in rows:
        # rendered, waits for its fact check: the three videos a buyer gets, plus the music note
        waiting = Path(config.DATA_DIR) / "ads_to_check" / f"ad_{b['id']}.mp4"
        keep = {f"{n}.mp4": waiting.with_name(f"{n}_{b['id']}.mp4") for n in SIZES}
        keep["music.txt"] = waiting.with_name(f"music_{b['id']}.txt")
        videos = [keep[f"{n}.mp4"] for n in SIZES]
        if upload and waiting.exists() and any(not_released(v) for v in videos if v.exists()):
            stats["held"] = stats.get("held", 0) + 1
            continue
        if upload and not waiting.exists():  # a dry run (tests) leaves the row as it was
            db.ex("UPDATE ad_brands SET render_attempts=render_attempts+1, updated_at=? WHERE id=?",
                  (db.iso(), b["id"]))
        with tempfile.TemporaryDirectory(prefix="adjob_") as tmp:
            try:
                job = make_job(b, Path(tmp))
                out = job / "out"
                if upload and waiting.exists():            # this exact file has passed: use it, never a new render
                    for name, src in keep.items():
                        if src.exists():
                            shutil.copy(src, out / name)
                    code, tail = 0, ""
                else:
                    code, tail = _run_cmd(cmd, job)
                why = f"video maker exit {code}: {tail}" if code else check_ad(out)
                if upload and not why and any(not_released(out / f"{n}.mp4") for n in SIZES):
                    waiting.parent.mkdir(parents=True, exist_ok=True)
                    for name, dst in keep.items():
                        shutil.copy(out / name, dst)
                    db.update("ad_brands", b["id"], {"render_error": "waits for its fact check", "updated_at": db.iso()})
                    stats["held"] = stats.get("held", 0) + 1
                    continue
                if why:
                    raise Skip(why)
                stills(out / "ad.mp4", out)
                if upload:
                    publish(b, out)
                    for f in keep.values():
                        f.unlink(missing_ok=True)
                stats["rendered"] += 1
            except Skip as e:
                db.update("ad_brands", b["id"], {"render_error": e.why[:300], "updated_at": db.iso()})
                stats["failed"] += 1
            except Exception as e:  # noqa: BLE001
                log.warning("ad render failed: %s", type(e).__name__)
                db.update("ad_brands", b["id"], {"render_error": type(e).__name__, "updated_at": db.iso()})
                stats["failed"] += 1
    return stats


def export_jobs(dest: str, limit: int = 5) -> list[str]:
    """Job folders for trying a video maker by hand (python -m creator_audit ads-jobs <folder>): nothing is
    uploaded or marked. Each folder is named after the brand id."""
    out = []
    for b in db.q("SELECT * FROM ad_brands WHERE stage='planned' ORDER BY created_at LIMIT ?", (limit,)):
        p = Path(dest) / f"ad_{b['id']}"
        try:
            make_job(b, p)
            out.append(str(p))
        except Skip:
            continue
    return out


# ------------------------------------------------------------------ the preview page
def get(token: str):
    return db.q1("SELECT * FROM ad_brands WHERE token=?", (token,)) if token else None


def is_expired(b) -> bool:
    exp = db.parse_iso(b["expires_at"])
    return b["stage"] in ("expired", "optout") or bool(exp and exp < db.now() and not b["paid_at"])


def record_visit(b) -> None:
    first = not b["first_visit_at"]
    db.ex("UPDATE ad_brands SET visits=visits+1, first_visit_at=COALESCE(first_visit_at, ?), "
          "stage=CASE WHEN stage IN ('contacted','rendered') THEN 'visited' ELSE stage END, updated_at=? WHERE id=?",
          (db.iso(), db.iso(), b["id"]))
    if first and b["emails_sent"]:
        emailer.alert("Spec ad opened", f"A store opened its ad preview. Admin: {config.admin_link('/admin/ads')}",
                      push="A store opened its ad preview", click=config.link(f"/ad/{b['token']}?staff=1"),
                      priority="high", tags="eyes")


def video_url(b, kind: str = "mp4") -> str | None:
    return f"{config.BASE_URL}/i/{b['video_key']}.{kind}" if b["video_key"] else None


def take_down_day(b) -> str:
    from . import local
    exp = db.parse_iso(b["expires_at"]) or (db.now() + timedelta(days=config.ADS_TAKE_DOWN_DAYS))
    return local._short_day(exp)


def add_request(b, source: str, text: str, from_email: str | None = None, msg_id: str | None = None) -> int:
    rid = db.insert("ad_requests", {"brand_id": b["id"], "source": source, "message": text[:2000],
                                    "from_email": from_email, "msg_id": msg_id, "created_at": db.iso()})
    emailer.alert("Change request on a spec ad", f"{b['name']} asked for a change ({source}):\n\n{text[:1500]}\n\n"
                  f"Admin: {config.admin_link('/admin/ads#requests')}",
                  push="A store asked for a change to its ad", click=config.admin_link("/admin/ads#requests"),
                  priority="high", tags="pencil2")
    return rid


def optout(b, reason: str = "deleted on the ad page") -> None:
    db.ex("UPDATE ad_brands SET stage='optout', updated_at=? WHERE id=?", (db.iso(), b["id"]))
    for email, channel in ((b["contact_email"], None), (None, "ad:" + b["domain"])):
        if (email and not emailer.is_dnc(email)) or (channel and not emailer.is_dnc(None, channel)):
            db.ex("INSERT INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (email, channel, reason, db.iso()))
    take_files_down()


def take_files_down() -> int:
    """Files of deleted and expired previews go offline: one new deployment without them. Where the Cloudflare
    secrets are missing (the web server) nothing happens here, and the next scheduler pass does it."""
    from . import emailshots
    gone = db.q("SELECT s.path FROM shot_files s JOIN ad_brands a ON a.id=s.ad_brand_id "
                "WHERE a.stage IN ('expired','optout')")
    if not gone or not (config.CLOUDFLARE_API_TOKEN and config.CLOUDFLARE_ACCOUNT_ID):
        return 0
    try:
        emailshots.deploy({})  # lists live files only
    except Exception as e:  # noqa: BLE001  (tried again on the next pass)
        log.warning("ad take-down failed: %s", type(e).__name__)
        return 0
    for r in gone:
        db.ex("DELETE FROM shot_files WHERE path=?", (r["path"],))
    return len(gone)


def remind_requests() -> int:
    """A store asked for a change and was told it's coming: remind Nikko once, a day later."""
    rows = db.q("SELECT r.id, a.name FROM ad_requests r JOIN ad_brands a ON a.id=r.brand_id WHERE r.status='new' "
                "AND r.reminded_at IS NULL AND r.created_at<?", (db.iso(db.now() - timedelta(days=1)),))
    if rows:
        emailer.alert("Ad changes still open", "These stores wait for the change they asked for:\n\n"
                      + "\n".join(r["name"] for r in rows) + f"\n\nAdmin: {config.admin_link('/admin/ads#requests')}",
                      push=f"{len(rows)} ad change(s) still open", click=config.admin_link("/admin/ads#requests"),
                      priority="high", tags="pencil2")
    for r in rows:
        db.update("ad_requests", r["id"], {"reminded_at": db.iso()})
    return len(rows)


def expire() -> dict:
    """Previews past their take-down day go offline, page and files. Also reminds Nikko of open change requests."""
    rows = db.q("SELECT id FROM ad_brands WHERE expires_at IS NOT NULL AND expires_at<? AND paid_at IS NULL "
                "AND stage NOT IN ('expired','optout','paid')", (db.iso(),))
    for r in rows:
        db.update("ad_brands", r["id"], {"stage": "expired", "updated_at": db.iso()})
    return {"expired": len(rows), "files_down": take_files_down(), "reminded": remind_requests()}


# ------------------------------------------------------------------ emails (off until ADS_SEND)
# DRAFT wording (2026-12-11), not approved (product_ad_mockup_v1/Product_Ad_Emails_and_Page_DRAFT_v1.html). ADS_SEND stays off until
# Nikko approves it word for word and the videos are approved.
def ad_email(b, step: int) -> tuple[str, list]:
    """(subject, blocks) for email 1 (step 0), 2 (step 1) or 3 (step 2), in the website pitches' block format."""
    from . import local
    p = json.loads(b["product_json"])
    link = config.link(f"/ad/{b['token']}")
    gif = video_url(b, "gif")  # only when it was really made
    gif = gif if gif and db.q1("SELECT 1 AS x FROM shot_files WHERE path=?", (f"/i/{b['video_key']}.gif",)) else None
    sig = ("sig", ["Nikko", f"{config.BRAND} · reelkix.com"])
    subject = f"{local._possessive(b['name'])} new ad"
    if step == 0:
        blocks = [("p", f"Hi {b['name']} team,"),
                  ("p", f"I made a {config.ADS_SECONDS}-second ad for your {p['short_title']}, from the photos and "
                        "words already on your store." + (" Here's a preview:" if gif else ""))]
        blocks += [("img", gif, f"Ad for {p['short_title']}")] if gif else []
        blocks += [("link", "The full ad:", link, ""),
                   ("p", "It's sized for Reels, TikTok and Shorts. If you'd like 1 or 2 changes first (another "
                         "photo, different words, other music), just reply and tell me."), sig]
    elif step == 1:
        price = money(config.ADS_PRICE_CENTS / 100) if config.ADS_PRICE_CENTS else ""
        blocks = [("p", "Hi again,"),
                  ("p", f"Quick follow-up on the ad I made for your {p['short_title']}."
                        f"{' Here it is again:' if gif else ''}")]
        blocks += [("img", gif, f"Ad for {p['short_title']}")] if gif else []
        blocks += [("link", "The full ad:", link, "")]
        if price:
            blocks += [("p", f"It's yours for {price}, one time: the {config.ADS_SECONDS}-second ad in vertical, square and wide, "
                             "ready to post or run as an ad.")]
        blocks += [("p", "Reply with 1 or 2 changes you'd like and I'll make them first."), sig]
    else:
        blocks = [("p", "Hi,"),
                  ("p", f"Last note from me about your {p['short_title']} ad. I'll take the preview down on "
                        f"{take_down_day(b)}. If you'd like it, it's here until then:"),
                  ("link", "", link, ""), sig]
    return subject, blocks


def _thread(b) -> tuple[str | None, str | None]:
    r = db.q1("SELECT subject, message_id FROM emails WHERE ad_brand_id=? AND status='sent' AND kind='outreach' "
              "ORDER BY id LIMIT 1", (b["id"],))
    return (r["subject"], r["message_id"]) if r else (None, None)


def send_due() -> dict:
    if not config.ADS_SEND:
        return {"skipped": "ADS_SEND off (emails and videos not approved yet)"}
    from . import local
    from .outreach import _sent_today
    res = {"sent": 0, "followups": 0, "blocked": 0}
    room = config.OUTREACH_DAILY_SEND_LIMIT - _sent_today() - local.website_sends_held()
    cutoff = db.iso(db.now() - timedelta(days=config.ADS_FOLLOWUP_DAYS))
    follow = db.q("SELECT * FROM ad_brands WHERE stage='contacted' AND emails_sent BETWEEN 1 AND ? "
                  "AND last_emailed_at<=? AND replied_at IS NULL AND first_visit_at IS NULL "
                  "AND id NOT IN (SELECT brand_id FROM ad_requests)", (config.ADS_MAX_FOLLOWUPS, cutoff))
    first = db.q("SELECT * FROM ad_brands WHERE stage='rendered' AND emails_sent=0 AND video_key IS NOT NULL "
                 "AND contact_email IS NOT NULL ORDER BY rendered_at")
    for b, kind in [(b, "follow") for b in follow] + [(b, "first") for b in first]:
        done = res["sent"] + res["followups"]
        if room <= 0 or (config.PITCH_MAX_PER_PASS and done >= config.PITCH_MAX_PER_PASS):
            break
        if not local.in_local_send_hours(f"x {b['region'] or 'NY'}"):
            continue
        if emailer.is_dnc(b["contact_email"], "ad:" + b["domain"]) or is_expired(b):
            res["blocked"] += 1
            continue
        sender = local.pitch_sender()
        if sender is None:
            res["zoho_cap"] = 1
            break
        from_addr, smtp = sender
        step = b["emails_sent"] if kind == "follow" else 0
        subject, blocks = ad_email(b, step)
        thread_subject, thread_id = (None, None) if kind == "first" else _thread(b)
        if thread_subject:
            subject = "Re: " + re.sub(r"^(re:\s*)+", "", thread_subject, flags=re.I)
        html, text = local._compose(blocks, config.link(f"/ad/{b['token']}"))
        try:
            eid = emailer.send("outreach" if kind == "first" else "outreach_followup", b["contact_email"], subject,
                               html, text, channel_id="ad:" + b["domain"], business=True, from_addr=from_addr,
                               smtp=smtp, reply_to=local.pitch_reply_to(smtp),
                               in_reply_to=thread_id, msgid_domain=config.PITCH_MSGID_DOMAIN)
        except emailer.SendBlocked:
            res["blocked"] += 1
            continue
        db.update("emails", eid, {"ad_brand_id": b["id"]})
        fields = {"emails_sent": b["emails_sent"] + 1, "last_emailed_at": db.iso(), "updated_at": db.iso()}
        if kind == "first":
            fields.update({"stage": "contacted",
                           "expires_at": db.iso(db.now() + timedelta(days=config.ADS_TAKE_DOWN_DAYS))})
        db.update("ad_brands", b["id"], fields)
        res["sent" if kind == "first" else "followups"] += 1
        room -= 1
    return res


# ------------------------------------------------------------------ admin summary
def summary() -> dict:
    stages = {r["stage"]: r["n"] for r in db.q("SELECT stage, COUNT(*) AS n FROM ad_brands GROUP BY stage")}
    cands: dict[str, int] = {}
    for r in db.q("SELECT status, COUNT(*) AS n FROM ad_candidates GROUP BY status"):
        cands[r["status"]] = r["n"]
    return {"stages": stages, "candidates": cands, "cc": _state("cc_cursor2") or {}, "last": _state("last_find") or {},
            "render_cmd": bool(config.ADS_RENDER_CMD), "send": config.ADS_SEND, "price": config.ADS_PRICE_CENTS}
