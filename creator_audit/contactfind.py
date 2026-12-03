"""Find a public email for a local business, automatically and legally (no AI, no scraping of sites that forbid it).

Two steps, cheapest first:
1. Their OWN website, read deeper than the redesign check: up to 8 pages (contact, about, quote, location,
   footer pages), plus emails that site builders hide from plain text (Cloudflare "email protection",
   structured business data, mailto links). Only addresses on their own domain or a personal mailbox
   (gmail, yahoo...) count, so a web designer's "site by" address is never picked.
2. A web search for the business (Tavily, free 1,000 searches a month, key in TAVILY_API_KEY). Local
   directories, chamber of commerce listings, and Facebook/Instagram page snippets that show up in search
   are read; an email is only accepted from a page that ALSO shows the business's own phone number, and
   only the address printed nearest that number. Sites whose terms forbid automated reading (Facebook,
   Instagram, Yelp, BBB, LinkedIn, Nextdoor...) are never fetched: only the search engine's own snippet is used.

Everything respects robots.txt. Nothing here sends anything: it only fills contact_email + where it was published.
"""
from __future__ import annotations

import html as htmllib
import json
import logging
import re
from urllib.parse import unquote, urljoin, urlparse

import requests

from . import config, db, sitecheck

log = logging.getLogger("contactfind")

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}")
PERSONAL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com", "icloud.com", "me.com", "msn.com",
            "live.com", "comcast.net", "att.net", "sbcglobal.net", "verizon.net", "bellsouth.net", "cox.net",
            "charter.net", "protonmail.com", "proton.me", "ymail.com", "mail.com", "earthlink.net", "frontier.com",
            "windstream.net", "centurylink.net", "q.com", "roadrunner.com", "twc.com", "rocketmail.com", "gmx.com"}
# never fetched (terms forbid automated reading); their search snippets are still usable
NO_FETCH = ("facebook.com", "instagram.com", "yelp.com", "bbb.org", "linkedin.com", "nextdoor.com", "tiktok.com",
            "x.com", "twitter.com", "google.com", "angi.com", "homeadvisor.com", "thumbtack.com", "houzz.com",
            "yellowpages.com", "mapquest.com", "tripadvisor.com", "indeed.com", "glassdoor.com", "porch.com")
JUNK_LOCAL = ("noreply", "no-reply", "donotreply", "example", "test", "user", "username", "email", "yourname",
              "name", "privacy", "abuse", "webmaster", "postmaster", "sentry", "wix", "support@squarespace")
WANT_PAGES = ("contact", "about", "quote", "estimate", "location", "reach", "connect", "book", "appointment",
              "schedule", "hours", "team", "privacy", "terms", "faq")
TAVILY_URL = "https://api.tavily.com/search"


def _domain(u: str) -> str:
    return sitecheck._root(urlparse(u if "://" in u else "https://" + u).hostname)


def _digits(s: str) -> str:
    d = re.sub(r"\D", "", s or "")
    return d[-10:] if len(d) >= 10 else ""


def _cf_decode(hexs: str) -> str:
    try:
        key = int(hexs[:2], 16)
        return "".join(chr(int(hexs[i:i + 2], 16) ^ key) for i in range(2, len(hexs), 2))
    except ValueError:
        return ""


def emails_in_html(raw: str) -> list[str]:
    """Every address in a page, including ones hidden from plain text, in page order."""
    found: list[str] = []
    for h in re.findall(r'data-cfemail="([0-9a-fA-F]+)"', raw) + re.findall(r"email-protection#([0-9a-fA-F]+)", raw):
        found.append(_cf_decode(h))
    for m in re.findall(r'mailto:([^"\'?>\s]+)', raw, flags=re.I):
        found.append(unquote(m))
    for block in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', raw, flags=re.S | re.I):
        found += re.findall(r'"email"\s*:\s*"([^"]+)"', block)
    text = htmllib.unescape(re.sub(r"<[^>]+>", " ", raw))
    text = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text, flags=re.I)
    text = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", text, flags=re.I)
    found += EMAIL_RE.findall(text)
    out = []
    for e in found:
        e = e.strip().strip(".").lower().removeprefix("mailto:")
        if EMAIL_RE.fullmatch(e) and e not in out and _plausible(e):
            out.append(e)
    return out


def _plausible(e: str) -> bool:
    local, _, dom = e.partition("@")
    if any(local == j or local.startswith(j) for j in JUNK_LOCAL) or any(b in e for b in sitecheck.BAD_EMAIL_PARTS):
        return False
    if re.search(r"\.(png|jpe?g|gif|webp|svg|css|js)$", dom) or len(local) > 40 or re.fullmatch(r"[0-9a-f]{16,}", local):
        return False
    return True


def _rank(emails: list[str], own: str) -> list[str]:
    ok = [e for e in emails if e.split("@")[1] in PERSONAL or _domain(e.split("@")[1]) == own]
    return sorted(ok, key=lambda e: (_domain(e.split("@")[1]) != own,
                                     e.split("@")[0] not in ("info", "contact", "hello", "office", "service", "sales")))


# ------------------------------------------------------------------ step 1: their own website, deeper
def site_emails(url: str, max_pages: int = 8) -> dict:
    """{'email', 'source', 'facebook', 'instagram', 'pages'} from their own site; email None if none found."""
    out = {"email": None, "source": None, "facebook": None, "instagram": None, "pages": 0}
    if not url:
        return out
    if not url.startswith("http"):
        url = "https://" + url
    own = _domain(url)
    try:
        if not sitecheck.allowed(url):
            return out
        final, raw, _, _ = sitecheck.fetch(url, timeout=10)
    except Exception:  # noqa: BLE001
        return out
    pages = [(final, raw)]
    links = []
    for href in re.findall(r'href="([^"#]+)', raw):
        full = urljoin(final, htmllib.unescape(href))
        u = urlparse(full)
        if u.scheme in ("http", "https") and _domain(full) == own and full.rstrip("/") != final.rstrip("/"):
            key = u.path.lower()
            if any(w in key for w in WANT_PAGES) and full not in links:
                links.append(full)
    links.sort(key=lambda x: next((i for i, w in enumerate(WANT_PAGES) if w in urlparse(x).path.lower()), 99))
    for sub in links[:max_pages - 1]:
        try:
            if sitecheck.allowed(sub):
                f, h, _, _ = sitecheck.fetch(sub, timeout=8)
                pages.append((f, h))
        except Exception:  # noqa: BLE001
            continue
    out["pages"] = len(pages)
    for f, h in pages:
        for k, host in (("facebook", "facebook.com"), ("instagram", "instagram.com")):
            m = re.search(rf'href="(https?://(?:www\.|m\.)?{host}/[A-Za-z0-9_.\-/]+)"', h)
            if m and not out[k] and not re.search(r"sharer|share|intent|plugins|dialog|/p/|/reel/", m.group(1)):
                out[k] = m.group(1)
        ranked = _rank(emails_in_html(h), own)
        if ranked and not out["email"]:
            out["email"], out["source"] = ranked[0], f"published on their website ({f})"
    return out


# ------------------------------------------------------------------ step 2: web search for the business
def search_ready() -> bool:
    return bool(config.TAVILY_API_KEY)


def _count_search() -> bool:
    month = db.now().strftime("%Y-%m")
    row = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='web_search'", (month,))
    if row and row["n"] >= config.WEB_SEARCH_MONTHLY_CAP:
        return False
    db.ex("INSERT INTO api_calls (month, sku, n) VALUES (?,?,1) ON CONFLICT(month, sku) DO UPDATE SET n=api_calls.n+1",
          (month, "web_search"))
    return True


def searches_left() -> int:
    month = db.now().strftime("%Y-%m")
    row = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='web_search'", (month,))
    return config.WEB_SEARCH_MONTHLY_CAP - (row["n"] if row else 0)


def _search(query: str) -> list[dict]:
    if not search_ready() or not _count_search():
        return []
    try:
        r = requests.post(TAVILY_URL, json={"query": query, "search_depth": "basic", "max_results": 8},
                          headers={"Authorization": f"Bearer {config.TAVILY_API_KEY}"}, timeout=25)
        if r.status_code != 200:
            log.warning("web search unavailable: HTTP %s", r.status_code)
            return []
        return r.json().get("results") or []
    except requests.RequestException as e:
        log.warning("web search unavailable: %s", type(e).__name__)
        return []


def _near_phone(text: str, phone10: str, window: int = 1500) -> list[str]:
    """Addresses printed near the business's own phone number. A page listing many businesses only gives us
    the one next to THEIR number; a page without their number gives nothing."""
    joined = re.sub(r"(?<=\d)[\s().\- ]+(?=\d)", "", text)
    out: list[str] = []
    for m in re.finditer(r"(?<!\d)1?" + re.escape(phone10) + r"(?!\d)", joined):
        for e in emails_in_html(joined[max(0, m.start() - window): m.end() + window]):
            if e not in out:
                out.append(e)
    return out


def _name_match(name: str, title: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("the", "and", "of", "llc", "inc", "co")]
    t = title.lower()
    return bool(words) and sum(w in t for w in words) / len(words) >= 0.6


def web_lookup(name: str, city: str, state: str, phone: str, website: str = "") -> dict:
    out = {"email": None, "source": None, "facebook": None, "instagram": None}
    p10 = _digits(phone)
    if not (name and p10 and search_ready()):
        return out
    pretty = f"({p10[:3]}) {p10[3:6]}-{p10[6:]}"
    results = _search(f'"{name}" {city} {state} {pretty} email')
    own = _domain(website) if website else ""
    for r in results:
        url, title, snippet = r.get("url") or "", r.get("title") or "", r.get("content") or ""
        host = (urlparse(url).hostname or "").lower().removeprefix("www.").removeprefix("m.")
        for k in ("facebook", "instagram"):
            if host == f"{k}.com" and not out[k] and _name_match(name, title):
                path = urlparse(url).path.strip("/").split("/")[0]
                if path and path not in ("p", "reel", "groups", "events", "marketplace", "people", "share", "watch"):
                    out[k] = f"https://www.{k}.com/{path}"
        text = f"{title}\n{snippet}"
        if not any(host == d or host.endswith("." + d) for d in NO_FETCH):
            try:
                if sitecheck.allowed(url):
                    _, raw, _, _ = sitecheck.fetch(url, timeout=8)
                    text = raw
            except Exception:  # noqa: BLE001
                pass
        if out["email"]:
            continue
        site_dom = _domain(url)
        for e in _near_phone(text, p10):
            # the listing site's own address (info@chamber.org) belongs to the listing site, not the business
            if _domain(e.split("@")[1]) == site_dom and site_dom != own:
                continue
            out["email"], out["source"] = e, f"listed with their phone number on {url}"
            break
    return out


def find(name: str, city: str, state: str, phone: str, website: str = "", site_emails_found: list | None = None) -> dict:
    """Best public email for one business: their own site first, then the web. Never raises."""
    res = {"email": None, "source": None, "facebook": None, "instagram": None, "method": "site"}
    try:
        if website and not site_emails_found:
            s = site_emails(website)
            res.update({k: s[k] for k in ("email", "source", "facebook", "instagram")})
        if not res["email"] and search_ready() and searches_left() > 0:
            w = web_lookup(name, city, state, phone, website)
            res["method"] = "web"
            for k in ("email", "source"):
                res[k] = res[k] or w[k]
            for k in ("facebook", "instagram"):
                res[k] = res[k] or w[k]
    except Exception as e:  # noqa: BLE001
        log.warning("contact lookup failed: %s", type(e).__name__)
    return res
