"""Spec product ads: make a short ad for an online store's own product before asking, then show it to them.

Nikko 2026-12-11: "build the spec ad engine ... but don't do videos as of yet" (the upgraded video maker is being
built and approved in another chat). So this module does everything except draw the video:

1. find    Live online stores, for free: Shopify stores from the Common Crawl index (their *.myshopify.com address
           redirects to their own domain), stores the website scan reads anyway (decent site + online shop), and
           addresses an admin imports. Each store's own public JSON says its country, size and products.
2. read    One store at a time, politely (Shopify rate-limits by IP). Nikko 2026-12-16: "aim for businesses and
           products that actually sell ... start with holiday christmas". A store is kept only when a product in stock
           at $15-150 has real reviews (ADS_MIN_REVIEWS, ADS_MIN_STARS) on the store's own page; that product is the
           ad. Tracking code on the homepage is only a label for the order (rank_key), never a claim: many stores load
           it later, so "not found" does not prove "no ads".
3. plan    A 15-second vertical ad plan from THEIR material only: product title, their photos, short phrases from
           their own description, their price (and their own sale price), their domain. Nothing invented.
4. render  The slot for the video maker (ADS_RENDER_CMD, not set yet). Job folder in, ad.mp4 out; the engine makes
           the poster and the email GIF and hosts all three on reelkix.com/i/ (the email-pictures Pages project).
           Nikko 2026-12-20: ads made by hand on the PC (and fact-checked there) come in through /api/ads/<id>/finished
           (upload_finished) and are hosted by the next pass (publish_uploads). Vertical reels only for now.
5. show    /ad/<token>: the ad in a phone, a change box, the buy button (once ADS_PRICE_CENTS is set) and a delete link.
6. email   Like the website pitches (person sender, the ad inside the email, reply to ask for changes). Wording
           approved by Nikko 2026-12-20 (product_ad_mockup_v1/Product_Ad_Emails_and_Page_DRAFT_v2.html): $99, the
           preview comes down 14 days after email 1. Before email 1 the store's price is read again; a changed price
           holds the email and tells Nikko.

The repo is public: logs and task results carry counts only, never a store, product or address.

Render contract (what the video maker gets and must leave behind):
    <job>/plan.json        the plan below, with "file" set on every image (images/0.jpg ...) and the logo
    <job>/images/N.jpg     their product photos, in the plan's order
    <job>/logo.<ext>       their logo, when their site has one
    <job>/out/ad.mp4       REQUIRED: 1080x1920, ADS_SECONDS long (give or take 1 s), H.264, under 25 MB
    <job>/out/ad_square.mp4, ad_wide.mp4    optional: 1080x1080 and 1920x1080 (Nikko 2026-12-20: vertical only for now)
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
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

from . import config, db, emailer, sitecheck

log = logging.getLogger("adspec")

CC_INDEX = "https://index.commoncrawl.org"
SHOPIFY_HOSTS = ("myshopify.com", "shopify.com", "shop.app", "shopifycdn.com")
# products ads platforms restrict or where a claim could hurt someone: never made into a spec ad
RESTRICTED = re.compile(r"dentur|dental|medical|prescription|\bcbd\b|\bthc\b|delta.?[89]|kratom|hemp|cannabis|"
                        r"\bvape|e-?cig|nicotine|tobacco|firearm|\bguns?\b|\bammo|holster|weapon|"
                        r"\bhap[eé]\b|\brap[eé]\b|\bsnuff|nukini|superfood|greens powder|\btonic\b|detox|postpartum|"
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


# what the targeting looks for (2026-12-16)
CLOTHES = re.compile(r"apparel|clothing|\bshirts?\b|t-?shirt|\btees?\b|hoodie|sweater|sweatshirt|\bdress(es)?\b|\bpants\b|"
                     r"jeans|leggings|shorts\b|skirt|jacket|\bcoats?\b|\bbras?\b|bikini|swimsuit|swimwear|underwear|lingerie|"
                     r"\bshoes?\b|sneaker|\bboots?\b|sandal|\bheels\b|\btops?\b|blouse|romper|jumpsuit|pajama|\brings?\b", re.I)
GOOD_KINDS = [
    ("pet", re.compile(r"\bpets?\b|\bdogs?\b|\bcats?\b|puppy|kitten", re.I)),
    ("candle", re.compile(r"candle|wax melt", re.I)),
    ("toys_games", re.compile(r"\btoys?\b|\bgames?\b|puzzle|plush|card deck|crayon|flash ?card", re.I)),
    ("food", re.compile(r"snack|chocolate|candy|cookie|coffee|\btea\b|\bteas\b|sauce|spice|seasoning|honey|jerky|popcorn|"
                        r"caramel|fudge|\bfood|gourmet", re.I)),
    ("craft", re.compile(r"craft|crochet|knit|yarn|\bsew|\bquilt|\bpaint|sticker|stationery|journal|hobby|\bdiy\b", re.I)),
    ("kitchen_home", re.compile(r"kitchen|\bmugs?\b|tumbler|cutting board|cookware|bakeware|\bhome\b|decor|blanket|pillow|"
                                r"ornament|\bvase|planter|towel|\blamp", re.I)),
    ("tools", re.compile(r"\btools?\b|gadget|flashlight|multi-?tool|organizer", re.I)),
    ("bags", re.compile(r"\bbags?\b|tote|wallet|backpack|pouch|keychain|accessor", re.I)),
]
GIFT = re.compile(r"\bgifts?\b(?![ -]?(?:cards?|certificates?))|stocking.?stuffer|\bholidays?\b|christmas|\bxmas\b", re.I)
BEST = re.compile(r"best.?sell|top.?sell|most.?popular", re.I)
PIXEL = re.compile(r"\bfbq\s*\(|connect\.facebook\.net|analytics\.tiktok\.com|facebook_pixel|\bttq\.", re.I)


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
def robots_ok(txt: str, path: str, agent: str) -> bool:
    """robots.txt as Google reads it: * and $ count (Python's own parser ignores them, and Shopify's rules use them),
    the longest matching rule wins, Allow wins a tie."""
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    fresh = False
    for line in txt.splitlines():
        key, _, val = line.split("#", 1)[0].partition(":")
        key, val = key.strip().lower(), val.strip()
        if key == "user-agent":
            if not fresh:
                groups.append(([], []))
            groups[-1][0].append(val.lower())
            fresh = True
        elif key in ("allow", "disallow"):
            fresh = False
            if groups and val:
                groups[-1][1].append((key == "allow", val))
    agent = agent.lower()
    mine = [g for g in groups if any(a != "*" and a and a in agent for a in g[0])] or [g for g in groups if "*" in g[0]]
    best = (-1, True)
    for _, rules in mine:
        for allow, pat in rules:
            rx = re.escape(pat.rstrip("$")).replace(r"\*", ".*") + ("$" if pat.endswith("$") else "")
            if re.match(rx, path):
                best = max(best, (len(pat), allow))
    return best[1]


class _Reader:
    """One request at a time, ADS_FETCH_GAP_S apart, robots.txt respected (cached per host), 429 = back off once,
    then stop the pass."""

    def __init__(self, gap: float | None = None):
        self.gap = config.ADS_FETCH_GAP_S if gap is None else gap
        self.last = 0.0
        self.robots: dict[str, str] = {}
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
            try:
                _, txt, status, _ = self._raw(f"https://{host}/robots.txt", "text/plain", 500_000)
                self.robots[host] = txt if status < 400 else ""
            except Skip:
                self.robots[host] = ""
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        return robots_ok(self.robots[host], path, sitecheck.UA)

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


def _tags(v) -> str:
    return (", ".join(str(x) for x in v) if isinstance(v, list) else str(v or ""))[:400]


def _what_it_buys(p: dict, cheapest: dict) -> dict:
    """The full description and every option with its price and stock, so a fact check can tell what the price on
    screen really buys. For checking only, never on screen."""
    text = re.sub(r"\s+", " ", _strip_tags(p.get("body_html") or "")).strip()
    return {"description": text[:4000], "price_option": str(cheapest.get("title") or "")[:120],
            "options": [{"option": str(v.get("title") or "")[:120], "price": _num(v.get("price")),
                         "in_stock": v.get("available")} for v in (p.get("variants") or [])[:100]]}


def shopify_product(p: dict, domain: str, currency: str) -> dict | None:
    """Their product as the ad needs it, or None if it can't carry an ad (no photo, no price, not a real product)."""
    what = f"{p.get('title', '')} {p.get('product_type', '')}"
    if NOT_A_PRODUCT.search(what) or RESTRICTED.search(what):
        return None
    variants = [v for v in p.get("variants") or [] if v.get("available", True) is not False]  # sold out = no ad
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
            "product_type": (p.get("product_type") or "")[:60], "updated_at": p.get("updated_at") or "",
            "id": str(p.get("id") or ""), "tags": _tags(p.get("tags")), **_what_it_buys(p, cheapest)}


def woo_product(p: dict) -> dict | None:
    what = p.get("name", "") + " " + " ".join(c.get("name", "") for c in p.get("categories") or [])
    if NOT_A_PRODUCT.search(what) or RESTRICTED.search(what) or not p.get("is_purchasable", True) or \
            not p.get("is_in_stock", True):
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
            "updated_at": "", "id": str(p.get("id") or ""),
            "tags": _tags([t.get("name", "") for t in p.get("tags") or [] if isinstance(t, dict)]),
            "reviews": int(_num(p.get("review_count"))), "stars": _num(p.get("average_rating"))}


def home_order(links: list[tuple[str, str]], base: str) -> list[str]:
    """Product handles in the order their homepage links them (featured products and best sellers come first)."""
    out = []
    for href, _ in links:
        path = urlparse(urljoin(base, href)).path
        m = re.search(r"/products?/([^/?#]+)/?$", path)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def suitable(p: dict) -> bool:
    """A product a 15-second ad can sell: in the price range, 2+ photos, a first photo big enough, no sizes to fit."""
    if not config.ADS_MIN_PRICE <= p["price"] <= config.ADS_MAX_PRICE or len(p["images"]) < 2:
        return False
    side = max(p["images"][0].get("w") or 0, p["images"][0].get("h") or 0)
    if side and side < 1000:
        return False
    return not CLOTHES.search(f"{p['title']} {p.get('product_type', '')}")


def _rating(r) -> tuple[int, float]:
    """(reviews, stars out of 5) from a schema.org aggregateRating."""
    if isinstance(r, list):
        r = r[0] if r else {}
    if not isinstance(r, dict):
        return 0, 0.0

    def n(v) -> float:
        return _num(str(v if v is not None else "").replace(",", ""))
    best = n(r.get("bestRating")) or 5
    return int(n(r.get("reviewCount")) or n(r.get("ratingCount"))), round(n(r.get("ratingValue")) * 5 / best, 2)


def badge_reviews(html: str, product_id: str) -> tuple[int, float]:
    """The review app's own star badge for this very product (Judge.me, Loox): they carry the product's id."""
    if not product_id:
        return 0, 0.0
    for m in re.finditer(r"data-id=[\"']" + re.escape(product_id) + r"[\"']", html):
        part = html[m.end():m.end() + 700].split("data-id=", 1)[0]  # the next product's badge starts there
        n = re.search(r"data-(?:number-of-reviews|raters)=[\"'](\d+)", part)
        st = re.search(r"data-(?:average-rating|rating)=[\"']([\d.]+)", part)
        if n and st:
            return int(n[1]), _num(st[1])
    return 0, 0.0


def page_reviews(html: str, p: dict) -> tuple[int, float]:
    """Reviews of this product on its own page: the page's product data (JSON-LD), else the review app's badge.
    A rating of the whole shop (an Organization block) or of another product is never taken for this product's."""
    found: list[tuple[dict, tuple[int, float]]] = []

    def walk(x) -> None:
        if isinstance(x, list):
            for y in x:
                walk(y)
        elif isinstance(x, dict):
            kind = x.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if x.get("aggregateRating") and any(k in ("Product", "ProductGroup") for k in kinds):
                found.append((x, _rating(x["aggregateRating"])))
            for y in x.values():
                walk(y)
    for block in re.findall(r"(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>", html or ""):
        try:
            walk(json.loads(block.strip(), strict=False))
        except (ValueError, RecursionError):
            continue
    title = _clean_phrase(p["title"]).lower()
    for x, rating in found:
        same = _clean_phrase(_html.unescape(str(x.get("name") or ""))).lower() == title or \
            (p["handle"] and re.search(rf"/products?/{re.escape(p['handle'])}(?:[/?#]|$)",
                                       str(x.get("url") or x.get("@id") or "")))
        if same and rating[0]:
            return rating
    return badge_reviews(html or "", p.get("id") or "")


def proven(n: int, stars: float) -> bool:
    return n >= config.ADS_MIN_REVIEWS and config.ADS_MIN_STARS <= stars <= 5


def best_seller_path(links: list[tuple[str, str]], base: str) -> str | None:
    """The store's own best-seller collection, when its homepage links one. (Sorting /collections/all by best-selling
    is closed by Shopify's usual robots.txt, so it is never asked for.)"""
    for href, text in links:
        u = urlparse(urljoin(base, href))
        m = re.search(r"/collections/([^/?#]+)/?$", u.path)
        if m and _root(u.hostname or "") == _root(urlparse(base).hostname or "") and \
                (BEST.search(m[1]) or BEST.search(text or "")):
            return f"/collections/{m[1]}"
    return None


def prove(rd: _Reader, products: list[dict], home_html: str, order: list[str], best: list[str]) -> dict | None:
    """The product with the most reviews among the likely sellers: star badges on the homepage, then the product pages of
    the first three in (badge reviews, best-seller order, homepage order). None = nothing proven."""
    for p in products:
        p["reviews"], p["stars"] = badge_reviews(home_html, p["id"])

    def place(lst: list[str], h: str) -> int:
        return lst.index(h) if h in lst else 999
    line = sorted(products, key=lambda p: (-p["reviews"], place(best, p["handle"]), place(order, p["handle"]),
                                           -len(p["images"])))
    for p in line[:3]:
        try:
            _, txt, status, _ = rd.get(p["url"])
        except Skip:
            continue
        if status < 400:
            n, stars = page_reviews(txt, p)
            if n:
                p["reviews"], p["stars"] = n, stars
    good = [p for p in line if proven(p["reviews"], p["stars"])]
    return max(good, key=lambda p: p["reviews"]) if good else None  # line order breaks a tie


def targeting(hero: dict, home_links: list[tuple[str, str]], home_html: str, best: list[str], gift_cards: bool) -> dict:
    """Why this store and product, for the order only. Nothing here goes on screen or in an email."""
    core = f"{hero['title']} {hero.get('product_type', '')}"
    shop_gift = any("/collections/" in h and GIFT.search(f"{h.rsplit('/', 1)[-1].replace('-', ' ')} {t or ''}")
                    for h, t in home_links)
    return {"reviews": hero["reviews"], "stars": hero["stars"],
            "best_seller_place": best.index(hero["handle"]) + 1 if hero["handle"] in best else None,
            "gift": "product" if GIFT.search(f"{core} {hero.get('tags', '')}") else "store" if shop_gift else None,
            "tracking_code_seen": bool(PIXEL.search(home_html or "")),
            "kind": next((k for k, rx in GOOD_KINDS if rx.search(core)), None),
            "sells_gift_cards": gift_cards, "checked_at": db.iso()}


def rank_key(product: dict, today: date | None = None) -> tuple:
    """Best first. Until Christmas: gift products up to $100, then stores with a gift collection. Then: no tracking code
    seen on the homepage, the kinds of product that carry a short ad well, and the most reviews."""
    t = product.get("target") or {}
    today = today or db.now().date()
    gift = 0
    if today.month == 11 or (today.month == 12 and today.day <= 25):
        gift = {"product": 0, "store": 1}.get(t.get("gift") or "", 2) if product["price"] <= 100 else 2
    return gift, bool(t.get("tracking_code_seen")), not t.get("kind"), -int(t.get("reviews") or 0)


def ranked(extra: str = "") -> list:
    """Planned ads whose product is proven to sell, best first. Plans from before 2026-12-16 wait to be read again."""
    rows = db.q(f"SELECT * FROM ad_brands WHERE stage='planned' AND product_json LIKE ? {extra}", ('%"target"%',))
    rows = [b for b in rows if not RESTRICTED.search(json.loads(b["product_json"])["title"])]  # the list may have grown
    return sorted(rows, key=lambda b: (rank_key(json.loads(b["product_json"])), b["id"]))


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
                                                "words", "product_type", "price_option")},
        "check": {"description": product.get("description"), "options": product.get("options")},  # never on screen
        "target": product.get("target"),  # why this product (never on screen)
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


def _taken(domain: str, again=None) -> str | None:
    """Already ours in some way: a brand row (other than the one being read again), a website-pitch business on the
    same domain, or do-not-contact."""
    if db.q1("SELECT 1 AS x FROM ad_brands WHERE domain=? AND id!=?", (domain, again["id"] if again else 0)):
        return "duplicate"
    if db.q1("SELECT 1 AS x FROM businesses WHERE site_url LIKE ?", (f"%{domain}%",)):
        return "website_lane"
    if emailer.is_dnc(None, "ad:" + domain):
        return "dnc"
    return None


def read_store(host: str, source: str = "", rd: _Reader | None = None, again=None) -> int:
    """Read one store and save it with its ad plan (again = its ad_brands row: read afresh, same row). Returns the
    ad_brands id; raises Skip(why) or RateLimited."""
    rd = rd or _Reader()
    if source.endswith("woocommerce"):
        return _read_woo(host, source, rd, again)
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
    why = _taken(domain, again)
    if why:
        raise Skip(why)
    data, final, _ = rd.json(f"https://{domain}/products.json?limit=100")
    if not isinstance(data, dict) or not data.get("products"):
        raise Skip("no_products")
    if _root(urlparse(final).hostname or "") != domain:  # the domain moved: read under the new name next time
        domain = _root(urlparse(final).hostname or domain)
        if _taken(domain, again):
            raise Skip("duplicate")
    raw = data["products"]
    if not _active(raw):
        raise Skip("inactive")
    currency = (meta.get("currency") or "USD").upper()
    products = [x for x in (shopify_product(p, domain, currency) for p in raw) if x]
    if not products:
        raise Skip("no_products")
    products = [p for p in products if suitable(p)]
    if not products:
        raise Skip("no_fit")  # nothing in stock at a price and with photos that suit a short ad
    final, txt, status, _ = rd.get(f"https://{domain}/")
    if status >= 400 or "/password" in urlparse(final).path:
        raise Skip("closed")
    home = sitecheck._parse(final, txt)
    best: list[str] = []
    path = best_seller_path(home.links, final)
    if path:
        try:
            got, _, _ = rd.json(f"https://{domain}{path}/products.json?limit=24")
            best = [x.get("handle") or "" for x in got.get("products") or []] if isinstance(got, dict) else []
        except Skip:
            pass
    hero = prove(rd, products, txt, home_order(home.links, final), best)
    if not hero:
        raise Skip("no_reviews")
    hero["target"] = targeting(hero, home.links, txt, best,
                               any(re.search(r"gift ?card", p.get("title") or "", re.I) for p in raw))
    email, how = (again["contact_email"], again["contact_source"]) if again else _contact(rd, domain, home)
    if not email:
        raise Skip("no_email")
    store = {"name": (meta.get("name") or domain).strip(), "domain": domain, "platform": "shopify",
             "description": (meta.get("description") or home.meta.get("og:description") or "")[:300],
             "logo": urljoin(final, sitecheck._logo(home)) if sitecheck._logo(home) else None,
             "color": sitecheck._brand_color(home), "socials": sitecheck._socials([home])}
    region = STATES.get((meta.get("province") or "").lower(), "")
    return _save(store, hero, email, how, source, country, region, count, again)


def _read_woo(host: str, source: str, rd: _Reader, again=None) -> int:
    domain = _root(host)
    why = _taken(domain, again)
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
    best = [p["handle"] for p in products]  # the Store API sorted them by sales (orderby=popularity)
    fit = [p for p in products if suitable(p)]
    good = [p for p in fit if proven(p["reviews"], p["stars"])]
    if not good:
        raise Skip("no_reviews" if fit else "no_fit")
    hero = max(good, key=lambda p: p["reviews"])
    hero["target"] = targeting(hero, home.links, txt, best,
                               any(re.search(r"gift ?card", p.get("name") or "", re.I) for p in data))
    email, how = (again["contact_email"], again["contact_source"]) if again else _contact(rd, domain, home)
    if not email:
        raise Skip("no_email")
    store = {"name": _html.unescape(home.meta.get("og:site_name") or home.title.split("|")[0].split(" - ")[0]).strip()
             or domain, "domain": domain, "platform": "woocommerce",
             "description": (home.meta.get("description") or "")[:300],
             "logo": urljoin(final, sitecheck._logo(home)) if sitecheck._logo(home) else None,
             "color": sitecheck._brand_color(home), "socials": sitecheck._socials([home])}
    return _save(store, hero, email, how, source, "US" if config.ADS_COUNTRIES == ["US"] else "",
                 (again["region"] or "") if again else "", count, again)


def _save(store: dict, hero: dict, email: str, how: str, source: str, country: str, region: str, count: int,
          again=None) -> int:
    plan = make_plan(store, hero)
    now = db.iso()
    if again:
        db.update("ad_brands", again["id"], {
            "domain": store["domain"], "name": store["name"][:120], "products_count": count,
            "store_json": db.dumps(store), "product_json": db.dumps(hero), "plan_json": db.dumps(plan),
            "render_attempts": 0, "render_error": None, "updated_at": now})
        return again["id"]
    return db.insert("ad_brands", {
        "domain": store["domain"], "token": db.token(), "stage": "planned", "platform": store["platform"],
        "source": source.split(":")[0] or None, "name": store["name"][:120], "country": country or None,
        "region": region or None, "products_count": count, "contact_email": email, "contact_source": how,
        "store_json": db.dumps(store), "product_json": db.dumps(hero), "plan_json": db.dumps(plan),
        "created_at": now, "updated_at": now})


def _old_plans(limit: int) -> list:
    """Plans made before the targeting (2026-12-16): read again, nothing about them was ever made or sent."""
    return db.q("SELECT * FROM ad_brands WHERE stage='planned' AND emails_sent=0 AND video_key IS NULL "
                "AND product_json NOT LIKE ? ORDER BY id DESC LIMIT ?", ('%"target"%', limit))


def read_candidates(limit: int | None = None, budget_s: int | None = None, rd: _Reader | None = None) -> dict:
    limit = config.ADS_STORES_PER_PASS if limit is None else limit
    budget_s = config.ADS_FIND_BUDGET_S if budget_s is None else budget_s
    t0, rd = time.monotonic(), rd or _Reader()
    stats: dict[str, int] = {"read": 0, "planned": 0}
    before = rd.requests
    work = [("again", b) for b in _old_plans(limit)]
    if len(work) < limit:
        work += [("new", c) for c in db.q("SELECT * FROM ad_candidates WHERE status='new' ORDER BY created_at LIMIT ?",
                                          (limit - len(work),))]
    for kind, c in work:
        if time.monotonic() - t0 > budget_s:
            break
        stats["read"] += 1
        why = None
        try:
            if kind == "again":
                read_store(c["domain"], "again:" + (c["platform"] or ""), rd, again=c)
            else:
                read_store(c["host"], c["source"] or "", rd)
            stats["planned"] += 1
        except Skip as e:
            why = e.why
        except RateLimited:
            stats["rate_limited"] = 1
            break  # same store next pass
        except Exception as e:  # noqa: BLE001  one odd store never stops the rest
            log.warning("store read failed: %s", type(e).__name__)
            why = "error"
        if why:
            stats[why] = stats.get(why, 0) + 1
        if kind == "new":
            db.ex("UPDATE ad_candidates SET status=?, checked_at=? WHERE host=?",
                  ("skip:" + why if why else "done", db.iso(), c["host"]))
        elif why:
            db.update("ad_brands", c["id"], {"stage": "skipped", "skip_reason": why, "updated_at": db.iso()})
    stats["requests"] = rd.requests - before
    return stats


def _top_up() -> dict:
    waiting = db.q1("SELECT COUNT(*) AS n FROM ad_candidates WHERE status='new'")["n"]
    return discover_cc() if waiting < config.ADS_CANDIDATES_MAX else {}


def find() -> dict:
    """Scheduler task: top up the candidate list from Common Crawl, then read the next stores."""
    if not config.ADS_FIND:
        return {"skipped": "ADS_FIND off"}
    if (_state("batch_until") or "") > db.iso():
        return {"skipped": "a long store-finding run is on (one reader at a time)"}
    out: dict = {**_top_up(), **read_candidates()}
    _set_state("last_find", {**out, "at": db.iso()})
    return out


def batch(minutes: int, want: int) -> dict:
    """A long run by hand (ads-batch.yml): read stores until `want` proven plans wait or the time is up. Same polite pace
    as a normal pass, one store at a time; the scheduled finder pauses meanwhile."""
    t0, rd, pauses = time.monotonic(), _Reader(), 0
    total: dict[str, int] = {}
    try:
        while time.monotonic() - t0 < minutes * 60 and len(ranked()) < want:
            _set_state("batch_until", db.iso(db.now() + timedelta(minutes=20)))
            if not _old_plans(1):
                _top_up()
            st = read_candidates(limit=10, budget_s=600, rd=rd)
            for k, v in st.items():
                total[k] = total.get(k, 0) + v
            log.info("ads batch: %s", total)
            if st.get("rate_limited"):
                pauses += 1
                if pauses > 3:
                    break
                time.sleep(600)  # asked to slow down: a real pause, and after three of them we stop
            elif not st["read"]:
                break
    finally:
        _set_state("batch_until", None)
    out = {**total, "ready": len(ranked())}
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


SIZES = {"ad": (1080, 1920), "ad_square": (1080, 1080), "ad_wide": (1920, 1080)}  # what a buyer can get
REQUIRED = ("ad",)  # Nikko 2026-12-20: "just do the vertical reels for now"; square and wide go along when made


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
    """The vertical ad (plus any extra size that was made), and music we may use in a paid ad."""
    for name, size in SIZES.items():
        if name not in REQUIRED and not (out / f"{name}.mp4").exists():
            continue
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
    # a changed ad (after email 1) gets new file names: the old ones may sit in a browser cache for a year
    key = emailshots.key_for(b["token"], "ad1" if not b["emails_sent"] else "ad1-" + db.iso())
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
                                     "stage": b["stage"] if b["emails_sent"] else "rendered", "updated_at": db.iso()})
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
    # only products proven to sell, best first; plans from before that check (2026-12-16) are read again first
    rows = ranked("AND video_key IS NULL AND render_attempts < 3")[:limit]
    for b in rows:
        # rendered, waits for its fact check: the three videos a buyer gets, plus the music note
        waiting = Path(config.DATA_DIR) / "ads_to_check" / f"ad_{b['id']}.mp4"
        keep = {f"{n}.mp4": waiting.with_name(f"{n}_{b['id']}.mp4") for n in SIZES}
        keep["music.txt"] = waiting.with_name(f"music_{b['id']}.txt")
        videos = [keep[f"{n}.mp4"] for n in SIZES if n in REQUIRED or keep[f"{n}.mp4"].exists()]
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
                made = [n for n in SIZES if (out / f"{n}.mp4").exists()]
                if upload and not why and any(not_released(out / f"{n}.mp4") for n in made):
                    waiting.parent.mkdir(parents=True, exist_ok=True)
                    for name, dst in keep.items():
                        if (out / name).exists():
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
    uploaded or marked. Best first; the folder is named after its place and the brand id (01_ad_123), and ranked.json
    lists them with the reasons."""
    out, rows = [], []
    for b in ranked():
        if len(out) >= limit:
            break
        p = Path(dest) / f"{len(out) + 1:02d}_ad_{b['id']}"
        try:
            make_job(b, p)
            out.append(str(p))
            pr = json.loads(b["product_json"])
            rows.append({"place": len(out), "job": p.name, "store": b["name"], "product": pr["title"], "url": pr["url"],
                         "price": price_text(pr), "photos": len(pr["images"]), **(pr.get("target") or {})})
        except Skip:
            shutil.rmtree(p, ignore_errors=True)
    Path(dest).mkdir(parents=True, exist_ok=True)
    (Path(dest) / "ranked.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def export_details(dest: str, ids: list[int]) -> int:
    """The stores' own full product data (description, every option, price, stock), read fresh, for the fact check:
    ad_<id>_details.json each. Counts only in the log."""
    rd, n = _Reader(), 0
    Path(dest).mkdir(parents=True, exist_ok=True)
    for i in ids:
        b = db.q1("SELECT * FROM ad_brands WHERE id=?", (i,))
        if not b:
            continue
        p = json.loads(b["product_json"])
        out: dict = {"job": f"ad_{i}", "url": p["url"], "read_at": db.iso()}
        if b["platform"] == "woocommerce":
            urls = {"product": f"https://{b['domain']}/wp-json/wc/store/v1/products?slug={p['handle']}"}
        else:  # .js has each option's stock (prices in cents), .json has the fields as the store wrote them
            urls = {"js": p["url"] + ".js", "json": p["url"] + ".json"}
        for key, url in urls.items():
            try:
                out[key], _, _ = rd.json(url)
            except (Skip, RateLimited) as e:
                out[key + "_error"] = getattr(e, "why", "rate_limited")
        n += any(out.get(k) for k in urls)
        (Path(dest) / f"ad_{i}_details.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return n


# ------------------------------------------------------------------ ads made by hand on the PC (2026-12-20)
RELEASED_FILE = Path(__file__).with_name("ads_released.json")  # sha256 of every hand-made ad the PC's fact check released
UPLOAD_FILES = {"ad.mp4": 25_000_000, "poster.jpg": 2_000_000, "preview.gif": 1_000_000}


def _released_hashes() -> set[str]:
    """Fails closed: no list = nothing may come in."""
    try:
        return set(json.loads(RELEASED_FILE.read_text("utf-8")))
    except (OSError, ValueError):
        return set()


def price_cents(b) -> int:
    """What this ad costs: its own offer (Nikko 2026-12-20: the first photo ads at 50% off, $49.50; AI ads are the
    $99 ones), else ADS_PRICE_CENTS. 0 = no buy button."""
    if not config.ADS_PRICE_CENTS:
        return 0
    return int((json.loads(b["plan_json"] or "{}")).get("offer_cents") or config.ADS_PRICE_CENTS)


def upload_finished(bid: int, files: dict[str, bytes], music: str, price_cents: int, variant: str = "",
                    price_from: bool = False, offer_cents: int = 0) -> str | None:
    """A finished, fact-checked ad from the PC: kept in the database until the next pass hosts it. Returns why it was
    refused, or None. price_cents (+ the option's name, or "from" = their lowest price) is the price the ad shows: it is
    read again on their store before email 1."""
    b = db.q1("SELECT * FROM ad_brands WHERE id=?", (bid,))
    if not b:
        return "no such ad"
    if b["stage"] in ("optout", "expired", "paid", "skipped"):
        return f"this ad can't be changed now (stage {b['stage']})"
    if b["emails_sent"] and not open_change(b):  # after email 1 only the change a store asked for may replace it
        return f"this ad can't be changed now ({b['emails_sent']} email(s) sent, no change asked for)"
    for name, limit in UPLOAD_FILES.items():
        if not files.get(name) or len(files[name]) < 1_000:
            return f"{name} is missing"
        if len(files[name]) > limit:
            return f"{name} is too big"
    if hashlib.sha256(files["ad.mp4"]).hexdigest() not in _released_hashes():
        return "not fact-checked: ad.mp4 is not on the released list (ads_released.json)"
    if not music.strip():
        return "no music note (the track and the licence that allows paid ads)"
    if price_cents <= 0:
        return "no price"
    for name, data in files.items():
        db.put_blob(f"ad/{bid}/{name}", data)
    plan = json.loads(b["plan_json"] or "{}")
    plan["music"] = {**(plan.get("music") or {}), "used": music.strip()[:300]}
    plan["price_check"] = {"cents": int(price_cents), "variant": variant.strip()[:120], "from": bool(price_from)}
    if offer_cents > 0:
        plan["offer_cents"] = int(offer_cents)
    else:
        plan.pop("offer_cents", None)
    db.update("ad_brands", bid, {"plan_json": json.dumps(plan), "render_error": "uploaded: hosted on the next pass",
                                 "updated_at": db.iso()})
    return None


def open_change(b) -> bool:
    """The store asked for a change that isn't made yet: the buy button waits (they'd get the old ad)."""
    return bool(db.q1("SELECT 1 AS x FROM ad_requests WHERE brand_id=? AND status='new'", (b["id"],)))


def publish_uploads() -> dict:
    """Host the uploaded ads on reelkix.com/i/ (needs the Cloudflare secrets: the scheduler has them)."""
    rows = db.q("SELECT a.* FROM ad_brands a WHERE EXISTS (SELECT 1 FROM blobs WHERE key='ad/' || a.id || '/ad.mp4')")
    if not rows:
        return {"waiting": 0}
    if not (config.CLOUDFLARE_API_TOKEN and config.CLOUDFLARE_ACCOUNT_ID):
        return {"skipped": "Cloudflare secrets missing", "waiting": len(rows)}
    done = 0
    for b in rows:
        with tempfile.TemporaryDirectory(prefix="adup_") as tmp:
            out = Path(tmp)
            for name in UPLOAD_FILES:
                data = db.get_blob(f"ad/{b['id']}/{name}")
                if data:
                    (out / name).write_bytes(data)
            (out / "music.txt").write_text((json.loads(b["plan_json"] or "{}").get("music") or {}).get("used", ""),
                                           encoding="utf-8")
            try:
                publish(b, out)
            except Exception as e:  # noqa: BLE001  (tried again on the next pass)
                log.warning("ad upload hosting failed: %s", type(e).__name__)
                continue
        for name in UPLOAD_FILES:
            db.del_blob(f"ad/{b['id']}/{name}")
        if b["emails_sent"]:  # a change they asked for: it's made, and they get at least 7 more days to look
            db.ex("UPDATE ad_requests SET status='done', done_at=? WHERE brand_id=? AND status='new'", (db.iso(), b["id"]))
            exp = db.parse_iso(b["expires_at"])
            if exp and exp < db.now() + timedelta(days=7):
                db.update("ad_brands", b["id"], {"expires_at": db.iso(db.now() + timedelta(days=7))})
        done += 1
    return {"hosted": done, "waiting": len(rows) - done}


def price_still(b, rd: "_Reader | None" = None) -> str | None:
    """Why the price the ad shows is no longer on their store (read now), or None. No check saved = ok (older ads)."""
    chk = (json.loads(b["plan_json"] or "{}")).get("price_check")
    if not chk:
        return None
    p = json.loads(b["product_json"])
    rd = rd or _Reader()
    try:
        if b["platform"] == "woocommerce":
            return None  # the hand-made ads so far are all Shopify; WooCommerce prices are read in find()
        data, _, _ = rd.json(p["url"] + ".js")
    except (Skip, RateLimited):
        return "their product page couldn't be read just now"
    variants = [v for v in (data or {}).get("variants") or [] if v.get("available")]
    if not variants:
        return "the product is sold out or gone"
    if chk.get("from"):
        low = min(int(v.get("price") or 0) for v in variants)
        return None if low == chk["cents"] else f"their lowest price is now {money(low / 100)}"
    want = [v for v in variants if not chk.get("variant") or chk["variant"].lower() in (v.get("title") or "").lower()]
    if not want:
        return "the option shown in the ad is sold out or gone"
    return None if any(int(v.get("price") or 0) == chk["cents"] for v in want) else \
        f"the price shown ({money(chk['cents'] / 100)}) is no longer on their store"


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


# ------------------------------------------------------------------ emails (only while ADS_SEND is on)
# Wording approved by Nikko 2026-12-20, word for word (product_ad_mockup_v1/Product_Ad_Emails_and_Page_DRAFT_v2.html).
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
                         "photo, different words, other music), just reply and tell me."),
                  ("p", "Would you rather use your own video? Film your product, send it in, and I'll edit it into an "
                        "ad for you, at the same price."), sig]
    elif step == 1:
        price = money(price_cents(b) / 100) if price_cents(b) else ""
        blocks = [("p", "Hi again,"),
                  ("p", f"Quick follow-up on the ad I made for your {p['short_title']}."
                        f"{' Here it is moving:' if gif else ''}")]
        blocks += [("img", gif, f"Ad for {p['short_title']}")] if gif else []
        blocks += [("link", "The full ad:", link, "")]
        if price:
            blocks += [("p", f"It's yours for {price}, one time: the {config.ADS_SECONDS}-second ad, "
                             "ready to post or run as an ad.")]
        blocks += [("p", "Reply with any change you'd like and I'll make it first."), sig]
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
    today = db.now()
    holidays = (today.month == 12 and today.day >= 25) or (today.month == 1 and today.day == 1)
    rd = _Reader()
    for b, kind in [(b, "follow") for b in follow] + [(b, "first") for b in first]:
        done = res["sent"] + res["followups"]
        if room <= 0 or (config.PITCH_MAX_PER_PASS and done >= config.PITCH_MAX_PER_PASS):
            break
        where = f"x {b['region'] or 'NY'}"
        if not local.in_local_send_hours(where) or local.day_off(where):
            continue
        if emailer.is_dnc(b["contact_email"], "ad:" + b["domain"]) or is_expired(b):
            res["blocked"] += 1
            continue
        step = b["emails_sent"] if kind == "follow" else 0
        if step == 2 and holidays:  # Nikko 2026-12-20: no "last note" between Christmas and New Year's Day
            res["held_holiday"] = res.get("held_holiday", 0) + 1
            continue
        if kind == "first":  # the price in the ad must still be the price on their store
            why = price_still(b, rd)
            if why:
                if b["render_error"] != "price check: " + why:
                    db.update("ad_brands", b["id"], {"render_error": "price check: " + why, "updated_at": db.iso()})
                    emailer.alert("Spec ad held: price check", f"{b['name']}: {why}. The first email waits.\n\n"
                                  f"Admin: {config.admin_link('/admin/ads')}", push="A spec ad email waits: price check",
                                  click=config.admin_link("/admin/ads"), priority="high", tags="warning")
                res["held_price"] = res.get("held_price", 0) + 1
                continue
        sender = local.pitch_sender(b["contact_email"])
        if sender is None:  # the mailbox for this address is done for today; another address may still have room
            res["zoho_cap"] = 1
            continue
        from_addr, smtp = sender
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
