"""Their new site inside the pitch emails (Nikko 2026-12-11: "put the preview in the email, not as an attachment").

Per business, before it is emailed: the preview site is rendered here (same template as /m/<token>), captured on a
phone-sized browser (Playwright), and turned into
  /i/<key>.jpg  email 1: two phones (top of the site + the next section) and "Built for <name>", <=100 KB, 1200 px
                shown at 560 px
  /i/<key>.gif  email 2: the page scrolling on a phone, <=1 MB, 280 px wide; its first frame is the top of the site,
                so Outlook (first frame only) still shows something real
  /i/<key>.html the site itself (2026-12-15, Nikko: "Yes, build it"): the emailed link shows this copy at once while the
                free server wakes up (reelkix.com/go/), so nobody waits ~30 s in front of a spinner. It holds only
                their name, town and trade, their phone when it's from their own site or open data, and our words:
                no Google rating, hours, address or photos, no price, and no link that opens their preview
Files are hosted on the Cloudflare Pages project SHOTS_PAGES_PROJECT (free, never sleeps) through the direct-upload
API, the same calls wrangler makes; reelkix.com/i/* serves them (functions/_middleware.js). Every deployment must list
all files, so the hashes of earlier files are kept in shot_files and only new files are uploaded. One deployment per
pass (Pages allows 500 a month). <key> is a hash, never the preview token, so a picture's URL can't open a preview.

No tracking: plain <img> tags, no per-recipient URLs, nothing counted when they load.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import time
from datetime import timedelta
from pathlib import Path

import requests

from . import config, db, scenes

log = logging.getLogger("emailshots")
API = "https://api.cloudflare.com/client/v4"
VIEW = {"width": 390, "height": 760}
MAX_JPG = 100_000
MAX_GIF = 1_000_000
HEADERS_FILE = ("/i/*\n  Cache-Control: public, max-age=31536000, immutable\n  X-Robots-Tag: noindex\n"
                "  Access-Control-Allow-Origin: *\n")
SCENE_HOST = "http://scene.test"
HIDE_CSS = ".concept{display:none!important}"
FONT_PATHS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf",
              "/Library/Fonts/Arial Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf")


class ShotsError(Exception):
    pass


def available() -> bool:
    """Pictures can be made and hosted here: switched on, Cloudflare token set, Playwright + blake3 installed."""
    if not (config.EMAIL_SHOTS and config.CLOUDFLARE_API_TOKEN and config.CLOUDFLARE_ACCOUNT_ID):
        return False
    try:
        import blake3  # noqa: F401
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


def key_for(token: str, version: str = "") -> str:
    """The pictures' file name. `version` = the preview's requested changes, so a changed preview gets new files (the
    old ones may sit in an inbox or a cache for a year)."""
    return hashlib.sha256(f"shot:{token}:{version}".encode()).hexdigest()[:20]


# Bumped when the preview design changes, so businesses not emailed yet get pictures of the new design (2026-12-13:
# photo hero, less filler; v3 2026-12-14: full-bleed editorial redesign; v4 2026-12-15: fact-checked wording, a sample
# service list says it's a sample; v5 same day: the right page for barbers, Spanish restaurants, stores and dealers).
# Older keys stay valid for emails already sent.
DESIGN = "v7"  # v6: + the instant copy (.html); v7 2026-12-23: a page per kind of business, colours per trade, their own service names


def _key(b) -> str:
    from . import local
    return key_for(b["token"], (local._col(b, "preview_json") or "") + "|" + DESIGN + scenes.picture_mark(b))


def _needs(b) -> bool:
    """No pictures yet (never tried), or pictures of an older design."""
    from . import local
    key = local._col(b, "shot_key")
    return b["shots_at"] is None or bool(key and key != _key(b))


PROBE = "/i/ok.txt"
PROBE_HASH = "ba473bb0dbf8433c6dcc596c8f55d3da"  # file_hash(b"ok", "txt"): taking files down needs no blake3


def served(wait_s: int = 0) -> bool:
    """reelkix.com/i/ really serves the Pages project (site middleware deployed). Until it does, no email links a
    picture: a broken image in a first email looks worse than none."""
    end = time.time() + wait_s
    while True:
        try:
            r = requests.get(config.BASE_URL.rstrip("/") + PROBE, timeout=15)
            if r.status_code == 200 and r.text.strip() == "ok":
                return True
        except requests.RequestException:
            pass
        if time.time() >= end:
            return False
        time.sleep(5)


# ------------------------------------------------------------------ which businesses need pictures
def due(limit: int | None = None) -> list:
    """Businesses this pass will email (email 1 or 2) that have no pictures yet (never tried), in send order:
    first emails (no-site and broken sites first) and follow-ups in turn, as local.send_emails sends them. Only where it's send time now, so the
    Google details fetched here are the ones the send step reuses (same process, cached for an hour)."""
    from . import local
    limit = limit or config.PITCH_MAX_PER_PASS or 10
    soon = db.iso(db.now() - timedelta(days=max(config.LOCAL_FOLLOWUP_DAYS - 1, 0)))
    follow = db.q("SELECT * FROM businesses WHERE stage='contacted' AND emails_sent=1 AND last_emailed_at<=? "
                  "AND first_visit_at IS NULL AND hold_reason IS NULL AND (shots_at IS NULL OR shot_key IS NOT NULL) "
                  "AND contact_email IS NOT NULL ORDER BY last_emailed_at", (soon,))
    first = db.q("SELECT * FROM businesses WHERE stage IN ('approved','contacted') AND contact_email IS NOT NULL "
                 "AND approved_at IS NOT NULL AND emails_sent=0 AND hold_reason IS NULL "
                 "AND (shots_at IS NULL OR shot_key IS NOT NULL) ORDER BY approved_at")
    now_ok = [b for b in local.mix(local.first_order(first),
                                   sorted(follow, key=lambda b: (local._tier(b), b["last_emailed_at"])))
              if _needs(b) and local.in_local_send_hours(b["city"]) and local.local_weekday(b["city"]) < 5]
    return now_ok[:limit]


# ------------------------------------------------------------------ rendering
def _font(size: int):
    from PIL import ImageFont
    for p in FONT_PATHS:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def site_html(b, d: dict) -> tuple[str, dict]:
    """The preview site exactly as /m/<token> renders it (no chat button), and its content."""
    from . import local
    from .report import env
    c = local.site_content(b, d)  # not view=True: these pictures are stored files, so never their Google photos
    if c.get("scene"):
        c["scene"]["base"] = SCENE_HOST + c["scene"]["base"]  # _capture answers for it from our own files
    html = env.get_template(scenes.template(c)).render(c=c, mock=True, preview_link=None, assist=None)
    html = re.sub(r'/m/_stock/([a-z]+-\d\.jpg)', lambda m: _stock_data(m.group(1)), html)  # page has no server here
    return html.replace("</head>", f"<style>{HIDE_CSS}</style></head>", 1), c


_GETS_OLD = re.compile(r"[$€£]\s?\d|\b\d+\s?(?:dollars|bucks|% off|percent off)|\b\d{1,2}(?::\d\d)?\s?(?:[ap]\.?m\b|o'clock)|\b\d{1,2}:\d\d\b", re.I)


def _lasting(site_json: str | None) -> str | None:
    """Their own website's words without the lines that name a price or an opening time."""
    if not site_json:
        return site_json
    site = json.loads(site_json)
    for k, v in list(site.items()):
        if k in ("title", "description", "headline") and _GETS_OLD.search(str(v or "")):
            site[k] = ""
        elif k in ("paragraphs", "subheads", "services") and isinstance(v, list):
            site[k] = [x for x in v if not _GETS_OLD.search(str(x))]
    return json.dumps(site)


def instant_html(b, d: dict) -> str:
    """The copy of their site that opens at once (see the top of this file). Stock photos load from reelkix.com itself
    (the site folder has a copy of static/stock under /m/_stock/)."""
    from . import local
    from .report import env
    d = {**d, "phone": local.known_phone(b), "rating": None, "reviews": 0, "hours": None, "address": "",
         "photos": 0, "photo_refs": [], "review_quotes": []}
    b = dict(b, site_json=_lasting(b["site_json"]))
    c = scenes.away(local.site_content(b, d))
    return env.get_template(scenes.template(c)).render(c=c, mock=True, preview_link=None, assist=None)


def _stock_data(fname: str) -> str:
    """A stock photo inlined (data: URL), since the capture renders the page from a string with no server behind it."""
    from . import local
    f = local.STOCK_DIR / fname
    return "data:image/jpeg;base64," + base64.b64encode(f.read_bytes()).decode() if f.is_file() else ""


def _capture(browser, html: str) -> tuple[bytes, bytes, list[bytes]]:
    """(top screenshot, next-section screenshot, scroll frames) at phone size."""
    ctx = browser.new_context(viewport=VIEW, device_scale_factor=2, is_mobile=True, has_touch=True,
                              reduced_motion="reduce",  # the site shows every section at once (no fade-in)
                              user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
                                         "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
    try:
        ctx.route(SCENE_HOST + "/m/_scene/**", lambda r: r.fulfill(
            path=scenes.DIR / r.request.url.split("/m/_scene/")[1].split("?")[0], content_type="image/webp"))
        pg = ctx.new_page()
        try:
            pg.set_content(html, wait_until="networkidle", timeout=45_000)
        except Exception:  # noqa: BLE001  slow photos: capture what loaded
            pass
        pg.wait_for_timeout(800)
        top = pg.screenshot(type="png")
        # the next part of the page: the first section heading below the opening screen. A 3D design: the same screen with the scene used
        moves = pg.evaluate("typeof sceneShow === 'function' && (sceneShow(), true)")
        if moves:
            pg.wait_for_timeout(1500)
        else:
            pg.evaluate("""() => {
              const hs = [...document.querySelectorAll('section h2, main h2, h2')];
              const h = hs.find(e => e.getBoundingClientRect().top > 520) || null;
              if (h) { h.scrollIntoView(); window.scrollBy(0, -110); } else { window.scrollTo(0, 760); }
            }""")
        pg.wait_for_timeout(500)
        second = pg.screenshot(type="png")
        # the scroll, for the GIF: 1 s on the top, down to ~3 screens, 1 s at the end
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)
        frames = []
        hold = pg.screenshot(type="png")
        frames += [top] * 5 + [hold] * 7 if moves else [hold] * 6
        height = pg.evaluate("document.documentElement.scrollHeight")
        stop, y = max(0, min(height - VIEW["height"], 2400)), 0
        while y < stop:
            y = min(y + 72, stop)
            pg.evaluate(f"window.scrollTo(0, {y})")
            pg.wait_for_timeout(60)
            frames.append(pg.screenshot(type="png"))
        frames += [frames[-1]] * 6
        return top, second, frames
    finally:
        ctx.close()


def _rounded(img, radius: int):
    from PIL import Image, ImageDraw
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, img.size[0] - 1, img.size[1] - 1], radius=radius, fill=255)
    out = Image.new("RGBA", img.size)
    out.paste(img, (0, 0), mask)
    return out


def _phone(png: bytes, screen_w: int = 320):
    from PIL import Image, ImageDraw
    shot = Image.open(io.BytesIO(png)).convert("RGB")
    screen_h = round(shot.height * screen_w / shot.width)
    shot = _rounded(shot.resize((screen_w, screen_h), Image.LANCZOS), 30)
    bez = 14
    ph = Image.new("RGBA", (screen_w + 2 * bez, screen_h + 2 * bez), (0, 0, 0, 0))
    ImageDraw.Draw(ph).rounded_rectangle([0, 0, ph.width - 1, ph.height - 1], radius=44, fill=(24, 24, 27, 255))
    ph.paste(shot, (bez, bez), shot)
    return ph


def _hex(c: str, fallback=(244, 239, 233)) -> tuple[int, int, int]:
    c = (c or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(x * 2 for x in c)
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return fallback


def make_jpg(top: bytes, second: bytes, name: str, bg: str = "") -> bytes:
    """Email 1 picture: two phones and a label, 1200 x 860, JPEG under MAX_JPG."""
    from PIL import Image, ImageDraw
    W, H = 1200, 860
    canvas = Image.new("RGB", (W, H), _hex(bg))
    left, right = _phone(top), _phone(second)
    gap = 70
    x0 = (W - (left.width + right.width + gap)) // 2
    canvas.paste(left, (x0, 30), left)
    canvas.paste(right, (x0 + left.width + gap, 58), right)
    # label pill: "Built for <name>  ·  tap to see the whole site"
    draw = ImageDraw.Draw(canvas)
    font = _font(30)
    tail = "  ·  tap to see the whole site"
    shown = name
    while shown and draw.textlength(f"Built for {shown}{tail}", font=font) > W - 160:
        shown = shown[:-2].rstrip() + "…" if len(shown) > 3 else ""
    label = f"Built for {shown}{tail}" if shown else tail.strip(" ·")
    tw = draw.textlength(label, font=font)
    px, py, ph = 34, 760, 66
    draw.rounded_rectangle([(W - tw) / 2 - px, py, (W + tw) / 2 + px, py + ph], radius=33, fill=(255, 255, 255),
                           outline=(214, 205, 196), width=2)
    draw.text((W / 2, py + ph / 2), label, font=font, fill=(40, 34, 30), anchor="mm")
    for q in (82, 74, 66, 58, 50, 42):
        buf = io.BytesIO()
        canvas.save(buf, "JPEG", quality=q, optimize=True, progressive=True)
        if buf.tell() <= MAX_JPG:
            return buf.getvalue()
    return buf.getvalue()


def make_gif(frames: list[bytes]) -> bytes:
    """Email 2 picture: the scroll, 280 px wide, ~6 frames a second, under MAX_GIF (fewer colors/frames if needed)."""
    from PIL import Image
    imgs = []
    for f in frames:
        im = Image.open(io.BytesIO(f)).convert("RGB")
        imgs.append(im.resize((280, round(im.height * 280 / im.width)), Image.LANCZOS))
    out = b""
    for colors, every in ((96, 1), (64, 1), (64, 2), (48, 2)):
        seq = imgs[::every] if every > 1 else imgs
        pal = seq[0].quantize(colors=colors, method=Image.MEDIANCUT)
        q = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in seq]
        buf = io.BytesIO()
        q[0].save(buf, "GIF", save_all=True, append_images=q[1:], duration=166 * every, loop=0, optimize=True,
                  disposal=1)
        out = buf.getvalue()
        if len(out) <= MAX_GIF:
            return out
    return out


# ------------------------------------------------------------------ Cloudflare Pages direct upload
def file_hash(data: bytes, ext: str) -> str:
    """The asset key wrangler uses: blake3(base64(content) + extension), first 32 hex characters."""
    import blake3
    return blake3.blake3((base64.b64encode(data).decode() + ext).encode()).hexdigest()[:32]


def _cf(method: str, path: str, *, token: str | None = None, **kw) -> dict:
    h = {"Authorization": f"Bearer {token or config.CLOUDFLARE_API_TOKEN}"}
    r = requests.request(method, API + path, headers=h, timeout=60, **kw)
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400 or not body.get("success", False):
        errs = "; ".join(e.get("message", "") for e in body.get("errors") or [])[:300]
        raise ShotsError(f"Cloudflare {method} {path.split('?')[0]}: HTTP {r.status_code} {errs}")
    return body.get("result") or {}


def _project() -> str:
    acct, name = config.CLOUDFLARE_ACCOUNT_ID, config.SHOTS_PAGES_PROJECT
    try:
        _cf("GET", f"/accounts/{acct}/pages/projects/{name}")
    except ShotsError as e:
        if "HTTP 404" not in str(e):
            raise
        _cf("POST", f"/accounts/{acct}/pages/projects", json={"name": name, "production_branch": "main"})
    return name


# a file that must not be online: its preview is deleted or expired; a bought or changed one loses its instant copy only
# (sent emails still show the pictures)
_GONE = ("(b.stage IN ('expired','optout') OR (s.path LIKE '%.html' AND (b.paid_at IS NOT NULL OR b.preview_json IS NOT "
         "NULL)))")


def live_manifest() -> dict[str, str]:
    """Every file still in use: website-pitch pictures and spec-ad files whose preview hasn't expired or been deleted
    (each deployment lists all of them, so anything left out goes offline)."""
    rows = db.q("SELECT s.path, s.hash FROM shot_files s JOIN businesses b ON b.id=s.business_id "
                f"WHERE NOT {_GONE}")
    rows += db.q("SELECT path, hash FROM shot_files WHERE business_id IS NULL AND ad_brand_id IS NULL")  # the 3D designs' pictures
    rows += db.q("SELECT s.path, s.hash FROM shot_files s JOIN ad_brands a ON a.id=s.ad_brand_id "
                 "WHERE a.stage NOT IN ('expired','optout')")
    return {r["path"]: r["hash"] for r in rows}


def deploy(new_files: dict[str, bytes]) -> None:
    """Upload new files and publish a deployment listing every live picture (earlier ones by hash)."""
    acct = config.CLOUDFLARE_ACCOUNT_ID
    name = _project()
    jwt = _cf("GET", f"/accounts/{acct}/pages/projects/{name}/upload-token")["jwt"]
    new_files = {**new_files, PROBE: b"ok"}
    hashes = {p: PROBE_HASH if p == PROBE else file_hash(body, p.rsplit(".", 1)[-1]) for p, body in new_files.items()}
    missing = set(_cf("POST", "/pages/assets/check-missing", token=jwt, json={"hashes": sorted(set(hashes.values()))})
                  or [])
    types = {"gif": "image/gif", "jpg": "image/jpeg", "txt": "text/plain", "mp4": "video/mp4",
             "webp": "image/webp", "html": "text/html; charset=utf-8"}
    batch = [{"key": hashes[p], "value": base64.b64encode(body).decode(), "base64": True,
              "metadata": {"contentType": types[p.rsplit(".", 1)[-1]]}}
             for p, body in new_files.items() if hashes[p] in missing]
    group, size = [], 0
    for item in batch:  # 10 files or ~20 MB per request at most (an ad video is a few MB)
        if group and (len(group) >= 10 or size + len(item["value"]) > 20_000_000):
            _cf("POST", "/pages/assets/upload", token=jwt, json=group)
            group, size = [], 0
        group.append(item)
        size += len(item["value"])
    if group:
        _cf("POST", "/pages/assets/upload", token=jwt, json=group)
    manifest = live_manifest()
    manifest.update(hashes)
    _cf("POST", "/pages/assets/upsert-hashes", token=jwt, json={"hashes": sorted(set(manifest.values()))})
    _cf("POST", f"/accounts/{acct}/pages/projects/{name}/deployments",
        files={"manifest": (None, json.dumps(manifest)), "branch": (None, "main"),
               "_headers": ("_headers", HEADERS_FILE.encode(), "text/plain")})


def _scene_files() -> dict[str, bytes]:
    """The 3D designs' pictures that aren't on the picture host yet (instant copies load them from there)."""
    have = {r["path"] for r in db.q("SELECT path FROM shot_files WHERE business_id IS NULL AND ad_brand_id IS NULL")}
    return {p: f.read_bytes() for p, f in scenes.files().items() if p not in have}


def _keep_scene_files(new: dict[str, bytes]) -> None:
    """Remember them, so every later deployment lists them too."""
    for path, body in new.items():
        db.ex("INSERT INTO shot_files (path, hash, created_at) VALUES (?,?,?) ON CONFLICT(path) DO UPDATE SET hash=excluded.hash",
              (path, file_hash(body, "webp"), db.iso()))


# ------------------------------------------------------------------ the pass
def run(limit: int | None = None, budget_s: int = 600) -> dict:
    """Make pictures for the businesses emailed next, then one deployment. A business whose pictures can't be made
    is marked tried (shots_at) and simply gets its emails without a picture."""
    if not available():
        return {"skipped": "EMAIL_SHOTS off, no Cloudflare token, or Playwright/blake3 not installed"}
    from . import local
    todo = due(limit)
    if not todo:
        return {"made": 0}
    live = served()
    if not live and db.q1("SELECT 1 AS x FROM shot_files LIMIT 1"):
        return {"skipped": f"{config.BASE_URL}/i/ isn't serving the pictures yet (deploy the site middleware)"}
    adopted = 0
    if live:  # pictures made in an earlier pass, before reelkix.com/i/ served them: just link them now
        for b in list(todo):
            key = _key(b)
            if db.q1("SELECT 1 AS x FROM shot_files WHERE path=?", (f"/i/{key}.jpg",)):
                db.update("businesses", b["id"], {"shot_key": key, "shots_at": db.iso()})
                todo.remove(b)
                adopted += 1
        if not todo:
            return {"made": 0, "linked": adopted}
    from playwright.sync_api import sync_playwright
    files, made, failed, t0 = {}, [], 0, time.time()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for b in todo:
                if time.time() - t0 > budget_s:
                    break
                # 2026-12-15: while the month's full Google calls are kept for visitors, the name-level call is enough
                # (no phone button or hours in the picture). Before, no email had ever had a picture: the pictures
                # started on 12-11 and December's full calls were down to the reserve since the 8th.
                d, _ = local._email_details(b)
                if not d:
                    continue
                d = {**d, "phone": d.get("phone") or local.known_phone(b)}
                try:
                    html, c = site_html(b, d)
                    top, second, frames = _capture(browser, html)
                    key = _key(b)
                    files[f"/i/{key}.jpg"] = make_jpg(top, second, d["name"], scenes.mail_bg(c) if c.get("scene") else c.get("soft") or "")
                    files[f"/i/{key}.gif"] = make_gif(frames)
                    if not local._col(b, "preview_json"):  # changed for them: the link goes to the real page
                        files[f"/i/{key}.html"] = instant_html(b, d).encode()
                    made.append((b, key))
                except Exception as e:  # noqa: BLE001
                    log.warning("pictures failed for business %s: %s", b["id"], type(e).__name__)
                    db.update("businesses", b["id"], {"shots_at": db.iso()})
                    failed += 1
        finally:
            browser.close()
    if not made:
        return {"made": 0, "failed": failed}
    scene_files = _scene_files() if any(scenes.design(b) == "scene" for b, _ in made) else {}
    deploy({**files, **scene_files})  # raises on Cloudflare errors: nothing is marked, the next pass tries again
    now = db.iso()
    _keep_scene_files(scene_files)
    live = live or served(wait_s=30)
    for b, key in made:
        for ext in ("jpg", "gif", "html"):
            path = f"/i/{key}.{ext}"
            if path not in files:
                continue
            db.ex("INSERT INTO shot_files (path, hash, business_id, created_at) VALUES (?,?,?,?) "
                  "ON CONFLICT(path) DO UPDATE SET hash=excluded.hash, created_at=excluded.created_at",
                  (path, file_hash(files[path], ext), b["id"], now))
        if live:  # otherwise linked by a later pass, once reelkix.com/i/ serves them
            db.update("businesses", b["id"], {"shot_key": key, "shots_at": now})
    sizes = {p: len(v) for p, v in files.items()}
    return {"made": len(made), "linked": adopted + (len(made) if live else 0), "failed": failed, "max_jpg": max((v for p, v in sizes.items() if p.endswith("jpg")), default=0),
            "max_gif": max((v for p, v in sizes.items() if p.endswith("gif")), default=0)}


def take_down() -> dict:
    """Files that must not be online any more (_GONE) go offline: one new deployment without them."""
    gone = db.q("SELECT s.path FROM shot_files s LEFT JOIN businesses b ON b.id=s.business_id "
                f"WHERE s.business_id IS NOT NULL AND (b.id IS NULL OR {_GONE})")
    if not gone or not (config.CLOUDFLARE_API_TOKEN and config.CLOUDFLARE_ACCOUNT_ID):
        return {"down": 0}
    deploy({})  # lists live files only; an error is logged by the scheduler and the next pass tries again
    for r in gone:
        db.ex("DELETE FROM shot_files WHERE path=?", (r["path"],))
    # looked up again later, such a business gets new pictures
    db.ex("UPDATE businesses SET shot_key=NULL, shots_at=NULL WHERE stage IN ('expired','optout') AND shot_key IS NOT NULL")
    return {"down": len(gone)}


def refresh(b) -> None:
    """A preview changed on request: its pictures are made again before its next email."""
    db.update("businesses", b["id"], {"shot_key": None, "shots_at": None})


def check() -> dict:
    """Go-live check for the picture host, sends nothing: one deployment with the probe file (and, while the 3D test is on, the
    3D designs' pictures that aren't there yet), then whether reelkix-img.pages.dev and reelkix.com/i/ serve them.
    (python -m creator_audit shots-check)"""
    if not (config.CLOUDFLARE_API_TOKEN and config.CLOUDFLARE_ACCOUNT_ID):
        return {"ok": False, "why": "no Cloudflare token/account"}
    new = _scene_files() if config.SCENE_TEST else {}
    deploy(new)
    _keep_scene_files(new)
    pages = f"https://{config.SHOTS_PAGES_PROJECT}.pages.dev{PROBE}"
    ok_pages = False
    for _ in range(12):
        try:
            r = requests.get(pages, timeout=15)
            ok_pages = r.status_code == 200 and r.text.strip() == "ok"
        except requests.RequestException:
            pass
        if ok_pages:
            break
        time.sleep(5)
    out = {"ok": ok_pages, "pages_dev": ok_pages, "reelkix_i": served(wait_s=10)}
    if config.SCENE_TEST:
        good = sum(_loads(p, f.read_bytes()) for p, f in scenes.files().items())
        out.update(scene_new=len(new), scene_ok=good, scene_all=len(scenes.files()))
        out["ok"] = ok_pages and good == out["scene_all"]
    return out


def _loads(path: str, want: bytes) -> bool:
    """The picture host gives exactly this picture (a new deployment can take a minute)."""
    for _ in range(6):
        try:
            r = requests.get(f"https://{config.SHOTS_PAGES_PROJECT}.pages.dev{path}", timeout=20)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/webp") and r.content == want:
                return True
        except requests.RequestException:
            pass
        time.sleep(5)
    return False
