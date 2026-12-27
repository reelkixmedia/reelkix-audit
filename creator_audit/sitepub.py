"""Publish every live customer site as static HTML to a separate free Netlify site, so paid sites load
instantly even while this (free, sleeping) server is asleep. reelkix.com proxies /s/* to that site, and
customer domains are mapped with host rules in its _redirects. Each deploy sends the full set of files
(Netlify's file-digest API only uploads the ones that changed)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import timedelta

import requests

from . import config, db, scenes

log = logging.getLogger("sitepub")
API = "https://api.netlify.com/api/v1"


def enabled() -> bool:
    return bool(config.NETLIFY_AUTH_TOKEN and config.NETLIFY_SITES_ID)


def site_content(site) -> dict:
    """Premium-template content for a paid site: the owner's confirmed answers win over everything else."""
    from . import copywriter, local
    s = json.loads(site["content_json"])
    owner = {"tagline": s.get("tagline"), "blurb": s.get("blurb"), "services": s.get("services"), "about": s.get("about"),
             "color": s.get("color"), "license_no": s.get("license_no")}
    theme = s.get("theme") or local.theme_for(s.get("type", ""))["key"]
    # no website of their own: the same stock photos as their preview (2026-12-15: the paid site had none). Their
    # Google photos and reviews can't come along: Google allows showing them live only, never a stored copy (places.py).
    photos = None if s.get("site") else [f"{config.BASE_URL}{p}" for p in local.stock_photos(
        theme, s.get("category", ""), s.get("type_label", ""))]
    c = copywriter.build(
        photos=photos or None, photo_source="stock" if photos else None,
        name=s["name"], theme_key=theme, city=s.get("city", ""),
        state=s.get("state", ""), phone=s.get("phone") or None, email=s.get("email"), address=s.get("address", ""),
        maps_uri=s.get("maps_uri") or None, hours=s.get("hours"), rating=s.get("rating"), reviews=s.get("reviews") or 0,
        site=s.get("site"), owner=owner, type_label=s.get("type_label", ""), category=s.get("category", ""))
    c["video"] = clean_video(**{k: str((s.get("video") or {}).get(k) or "") for k in ("url", "title")})
    # the 3D design they saw and bought (scenes.py)
    c = scenes.apply(c, s.get("scene"), own_headline=bool(s.get("tagline")), own_color=s.get("color") or (s.get("site") or {}).get("color"))
    return scenes.away(c)  # its pictures come from the picture host, which never sleeps


def clean_video(url: str = "", title: str = "") -> dict | None:
    """The how-to video on a customer's site (2026-12-22, the website + how-to video package). Only our own hosted files:
    https://reelkix.com/media/<...>.mp4, with its still picture next to it as .jpg."""
    url, title = url.strip(), title.strip()
    if not title or not re.fullmatch(re.escape(config.SITE_URL) + r"/media/[A-Za-z0-9_/-]+\.mp4", url):
        return None
    return {"url": url, "poster": url[:-4] + ".jpg", "title": title[:80]}


def site_html(site, c: dict | None = None) -> str:
    from . import assistant
    from .report import env
    c = c or site_content(site)
    # the website assistant: messages post to reelkix.com, which works from the customer's own domain too
    assist = (assistant.knowledge(c, mode="live", post=f"{config.BASE_URL}/s/{site['slug']}/lead")
              if assistant.enabled_for(site) and site["slug"] else None)
    return env.get_template(scenes.template(c)).render(c=c, mock=False, preview_link=None, assist=assist)


def _image(url: str) -> tuple[bytes, str] | None:
    """Their logo/photo, downloaded once and kept in the database, so the published site never depends on
    their old host. Returns (bytes, extension)."""
    key = "img:" + hashlib.sha1(url.encode()).hexdigest()
    cached = db.get_blob(key)
    ext = (re.search(r"\.(png|jpe?g|webp|gif|svg)(\?|$)", url.lower()) or [None, "jpg"])[1].replace("jpeg", "jpg")
    if cached:
        return cached, ext
    from . import sitecheck
    data = sitecheck.fetch_image(url)
    if not data:
        return None
    db.put_blob(key, data)
    return data, ext


def _localize(c: dict, slug: str, files: dict[str, bytes]) -> dict:
    """Swap remote image URLs for copies served next to the page."""
    from . import local

    def one(url):
        if not url or not url.startswith("http"):
            return url
        if url.startswith(f"{config.BASE_URL}/m/_stock/"):  # ours: straight from the app's own files
            name = url.rsplit("/", 1)[1]
            files[f"/s/{slug}/img/{name}"] = (local.STOCK_DIR / name).read_bytes()
            return f"img/{name}"
        got = _image(url)
        if not got:
            return None
        name = f"img/{hashlib.sha1(url.encode()).hexdigest()[:12]}.{got[1]}"
        files[f"/s/{slug}/{name}"] = got[0]
        return name
    c = dict(c)
    c["logo"] = one(c.get("logo"))
    alts = c.get("photo_alts") or {}
    pics = [(one(u), alts.get(u)) for u in c.get("photos") or []]
    c["photos"] = [p for p, _ in pics if p]
    c["photo_alts"] = {p: a for p, a in pics if p and a}
    c["hero_photo"] = one(c.get("hero_photo")) if c.get("hero_photo") not in (None, "") else None
    if c.get("scene"):
        which = c["scene"]["trade"]
        for f in (scenes.DIR / which).glob("*.webp"):
            files[f"/s/{slug}/img/{which}/{f.name}"] = f.read_bytes()
        c["scene"] = {**c["scene"], "base": f"img/{which}"}
    return c


def _clean_domain(d: str | None) -> str:
    d = (d or "").strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
    return d.removeprefix("www.")


def build_files() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    rules = []
    for site in db.q("SELECT * FROM sites WHERE status='live' AND slug IS NOT NULL ORDER BY id"):
        c = _localize(site_content(site), site["slug"], files)
        files[f"/s/{site['slug']}/index.html"] = site_html(site, c).encode("utf-8")
        dom = _clean_domain(site["domain"])
        if dom:
            for host in (dom, f"www.{dom}"):
                rules.append(f"https://{host}/*  /s/{site['slug']}/:splat  200!")
    files["/index.html"] = (f'<!doctype html><meta charset="utf-8"><title>{config.BRAND}</title>'
                            f'<meta http-equiv="refresh" content="0;url={config.SITE_URL}/">').encode()
    files["/_redirects"] = ("\n".join(rules + ["/*  /index.html  404"]) + "\n").encode()
    return files


def publish() -> dict:
    """Deploy all live sites. Returns a small summary; raises on API errors."""
    if not enabled():
        return {"skipped": "NETLIFY_AUTH_TOKEN / NETLIFY_SITES_ID not set"}
    h = {"Authorization": f"Bearer {config.NETLIFY_AUTH_TOKEN}"}
    files = build_files()
    digests = {path: hashlib.sha1(body).hexdigest() for path, body in files.items()}
    r = requests.post(f"{API}/sites/{config.NETLIFY_SITES_ID}/deploys", headers=h, json={"files": digests}, timeout=30)
    r.raise_for_status()
    dep = r.json()
    need = set(dep.get("required") or [])
    for path, body in files.items():
        if digests[path] in need:
            u = requests.put(f"{API}/deploys/{dep['id']}/files{path}", data=body, timeout=60,
                             headers={**h, "Content-Type": "application/octet-stream"})
            u.raise_for_status()
    domains = sorted({x for s in db.q("SELECT domain FROM sites WHERE status='live'") if (d := _clean_domain(s["domain"]))
                      for x in (d, f"www.{d}")})
    if domains:  # let Netlify answer (and issue HTTPS) for customer domains pointed at it
        requests.patch(f"{API}/sites/{config.NETLIFY_SITES_ID}", headers=h, json={"domain_aliases": domains},
                       timeout=30).raise_for_status()
    db.ex("UPDATE sites SET published_at=? WHERE status='live'", (db.iso(),))
    return {"deploy": dep["id"], "files": len(files), "uploaded": len(need), "domains": len(domains)}


def publish_safely() -> dict:
    try:
        return publish()
    except Exception as e:  # noqa: BLE001  (never block a customer flow on the static copy)
        log.exception("site publish failed")
        return {"error": str(e)[:200]}


def publish_pending() -> dict:
    """Scheduler task: retry when a live site changed after the last successful publish."""
    if not enabled():
        return {"skipped": "not configured"}
    if not db.q1("SELECT 1 FROM sites WHERE status='live' AND (published_at IS NULL OR published_at < live_at)"):
        return {"pending": 0}
    return publish_safely()


def _design() -> str:
    """Changes whenever the website design does, so every live site is checked again after we touch it."""
    from pathlib import Path
    t = Path(__file__).parent / "templates"
    return hashlib.sha1(b"".join((t / f).read_bytes().replace(b"\r\n", b"\n") for f in ("site2.html", "_assist.html", "site3d.html", *(f"scene_{k}.html" for k in scenes.TRADES)))).hexdigest()[:12]


def access_due(limit: int = 5) -> list:
    """Live sites whose current version, in the current design, hasn't been through the accessibility check yet."""
    d = _design()
    return [s for s in db.q("SELECT * FROM sites WHERE status='live' AND slug IS NOT NULL ORDER BY COALESCE(access_at, ''), id")
            if not s["access_at"] or s["access_at"] < (s["live_at"] or "") or json.loads(s["access_json"] or "{}").get("design") != d][:limit]


def check_access() -> dict:
    """Scheduler task (2026-12-25): every finished site, and every new version of it, is checked against the WCAG 2.2 A + AA
    rules a machine can test (access.py). The dated result is kept with the site; problems go to Nikko."""
    due = access_due()
    if not due:
        return {"due": 0}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"due": len(due), "skipped": "no browser here"}
    from . import access, emailer
    done = bad = 0
    with sync_playwright() as p:
        br = p.chromium.launch()
        try:
            for s in due:
                now, url = db.iso(), f"{config.BASE_URL}/s/{s['slug']}?fresh=1"
                try:
                    found = sorted(set(access.check(br, url=url)))
                except Exception as e:  # noqa: BLE001  (the page didn't open: try again next pass, tell Nikko once after 6 hours)
                    log.exception("accessibility check failed to run")
                    j = json.loads(s["access_json"] or "{}")
                    j.setdefault("failing_since", now)
                    if not j.get("told") and j["failing_since"] < db.iso(db.now() - timedelta(hours=6)):
                        j["told"] = True
                        emailer.alert(f"Accessibility check can't run on /s/{s['slug']}", f"It has failed for 6 hours: {str(e)[:300]}")
                    db.update("sites", s["id"], {"access_json": json.dumps(j)})
                    continue
                db.update("sites", s["id"], {"access_at": now, "access_json": json.dumps(
                    {"checked_at": now, "page": url, "rules": access.RULES, "design": _design(), "problems": found})})
                done += 1
                if found:
                    bad += 1
                    emailer.alert(f"Accessibility check: {len(found)} to fix on /s/{s['slug']}",
                                  "The automatic check found these on a customer's live site:\n\n" + "\n".join(f"- {x}" for x in found[:20]),
                                  push="A customer's website needs an accessibility fix", click=config.admin_link("/admin/local#sales"))
        finally:
            br.close()
    return {"due": len(due), "checked": done, "with_problems": bad}


def pro_due_alerts() -> int:
    """Done-for-you promises WEBSITE_PRO_DAYS business days after the owner sent their details: remind Nikko once, one
    business day before that."""
    from . import emailer
    n = 0
    for s in db.q("SELECT id, slug, first_live_at FROM sites WHERE plan='pro' AND status='live' AND pro_alert_at IS NULL "
                  "AND first_live_at IS NOT NULL"):
        day, today, left = db.parse_iso(s["first_live_at"]).date(), db.now().date(), config.WEBSITE_PRO_DAYS
        while day < today:
            day += timedelta(days=1)
            left -= day.weekday() < 5
        if left > 1:
            continue
        emailer.alert(f"Done-for-you website due: /s/{s['slug']}",
                      f"They sent their details on {s['first_live_at'][:10]} and were promised the finished site within "
                      f"{config.WEBSITE_PRO_DAYS} business days.\n\nSales: {config.admin_link('/admin/local#sales')}",
                      push="A done-for-you website is due", click=config.admin_link("/admin/local#sales"), priority="high")
        db.update("sites", s["id"], {"pro_alert_at": db.iso()})
        n += 1
    return n


def year_alerts() -> int:
    """Nikko 2026-12-14: the price keeps a site online for a year. 30 days before a site's year is up, tell Nikko
    (once per site) so he can email the owner about the next year. Nothing is charged automatically."""
    from . import emailer
    cut = db.iso(db.now() - timedelta(days=max(config.WEBSITE_TERM_DAYS - 30, 0)))
    # counted from the first day online; sites from before that column existed use their order date
    rows = db.q("SELECT * FROM (SELECT s.id, s.slug, COALESCE(s.first_live_at, o.created_at, s.live_at) AS since "
                "FROM sites s LEFT JOIN orders o ON o.id=s.order_id WHERE s.status='live' AND s.year_alert_at IS NULL) t "
                "WHERE since<=?", (cut,))
    for r in rows:
        end = db.parse_iso(r["since"]) + timedelta(days=config.WEBSITE_TERM_DAYS)
        emailer.alert(f"Website year ends {end:%b} {end.day}: /s/{r['slug']}",
                      f"The site /s/{r['slug']} has been online since {r['since'][:10]}. Its paid year ends "
                      f"{end:%B} {end.day}, {end.year}. Email the owner about the next year (nothing renews by itself).",
                      push="A website's paid year ends in 30 days")
        db.update("sites", r["id"], {"year_alert_at": db.iso()})
    return len(rows)
