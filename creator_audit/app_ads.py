"""Routes for spec product ads (adspec.py): the private ad page /ad/<token> (video, change box, buy button once a
price is set, delete link) and the admin page /admin/ads."""
from __future__ import annotations

import json
import time
from datetime import timedelta

from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import adspec, config, db, outreach
from .app import _worker, admin, app, money, msg, page


def _noindex(resp):
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


def _ctx(b, staff: bool, sent: bool = False, paid: bool = False) -> dict:
    p = json.loads(b["product_json"] or "{}")
    store = json.loads(b["store_json"] or "{}")
    from . import emailshots
    extras = []
    if b["paid_at"] and b["video_key"]:
        for name, label in (("ad_square", "Square (feeds)"), ("ad_wide", "Wide (your site, YouTube)")):
            path = f"/i/{emailshots.key_for(b['token'], name)}.mp4"
            if db.q1("SELECT 1 AS x FROM shot_files WHERE path=?", (path,)):
                extras.append({"label": label, "url": config.BASE_URL + path})
    # files only once the payment is recorded (Stripe webhook / success page); ?paid=1 alone just says thanks
    return {"b": b, "p": p, "store": store, "staff": staff, "sent": sent, "paid": bool(b["paid_at"]),
            "thanks": paid and bool(b["paid_at"]),
            "video": adspec.video_url(b, "mp4"), "poster": adspec.video_url(b, "jpg"), "extras": extras,
            "price": money(adspec.price_cents(b)) if adspec.price_cents(b) and not adspec.open_change(b) else "",
            "product_price": adspec.price_text(p),
            "take_down": adspec.take_down_day(b), "seconds": config.ADS_SECONDS,
            "color": store.get("color") or "#1e5ac8"}


@app.get("/ad/{token}", response_class=HTMLResponse)
def ad_preview(token: str, staff: str = "", sent: str = "", paid: str = ""):
    b = adspec.get(token)
    if not b:
        return msg("Not found", "This preview link isn't valid.", 404)
    if adspec.is_expired(b):
        return msg("This preview has been taken down", f"Email {config.SUPPORT_EMAIL} if you'd still like the ad.", 410)
    if staff != "1":  # our own looks (admin links) don't count as the store visiting
        adspec.record_visit(b)
        b = adspec.get(token)
    return _noindex(page("ad_preview.html", **_ctx(b, staff == "1", sent == "1", paid == "1")))


@app.post("/ad/{token}/change")
def ad_change(token: str, request: Request, message: str = Form(""), email: str = Form(""), website: str = Form(""),
              staff: str = Form("")):
    """The change box on the ad page: saved for Nikko (admin list + phone push); their emails stop."""
    b = adspec.get(token)
    wants_json = "application/json" in (request.headers.get("accept") or "")
    if not b or adspec.is_expired(b):
        raise HTTPException(404)
    text = (message or "").strip()
    if website or len(text) < 3:  # the hidden field is filled by bots only
        return JSONResponse({"ok": True}) if wants_json else RedirectResponse(f"/ad/{token}#change", 303)
    if email.strip() and not outreach.EMAIL_RE.match(email.strip()):
        return JSONResponse({"ok": False, "error": "email"}, status_code=400)
    recent = db.q1("SELECT COUNT(*) AS n FROM ad_requests WHERE brand_id=? AND created_at>=?",
                   (b["id"], db.iso(db.now() - timedelta(days=1))))["n"]
    if staff != "1" and recent < 5:
        adspec.add_request(b, "page", text[:1500], from_email=email.strip() or b["contact_email"])
    if wants_json:
        return JSONResponse({"ok": True})
    return RedirectResponse(f"/ad/{token}?sent=1{'&staff=1' if staff == '1' else ''}#change", status_code=303)


@app.post("/ad/{token}/delete", response_class=HTMLResponse)
def ad_delete(token: str, staff: str = Form("")):
    b = adspec.get(token)
    if not b:
        raise HTTPException(404)
    if staff != "1" and not b["paid_at"]:  # a buyer's files stay
        adspec.optout(b)
    return msg("Deleted", "Your preview is deleted and you won't get more emails from us.")


@app.post("/ad/{token}/buy")
def ad_buy(token: str):
    """Stripe checkout for the ad. Closed until ADS_PRICE_CENTS is set (priced after the sample ads)."""
    b = adspec.get(token)
    if not b or adspec.is_expired(b) or not b["video_key"] or not adspec.price_cents(b) or b["paid_at"] \
            or adspec.open_change(b):
        raise HTTPException(400, "Unknown product")
    # checkout can't outlive the preview: files of a preview past its take-down day are already offline
    # (Stripe: a session lasts 30 minutes to 24 hours)
    exp = db.parse_iso(b["expires_at"])
    left = (exp - db.now()).total_seconds() if exp else 86_400
    if left < 1_900:
        raise HTTPException(400, "Unknown product")
    ends = int(time.time() + min(left - 60, 86_000))
    if config.DEV_CHECKOUT:
        _paid(b, "dev_" + db.token(12), None)
        return RedirectResponse(f"/ad/{token}?paid=1", status_code=303)
    if not config.STRIPE_SECRET_KEY:
        return msg("Checkout is not open yet", f"Email {config.SUPPORT_EMAIL} and we'll help.", 503)
    import stripe
    stripe.api_key = config.STRIPE_SECRET_KEY
    p = json.loads(b["product_json"] or "{}")
    session = stripe.checkout.Session.create(
        mode="payment",
        line_items=[{"quantity": 1, "price_data": {"currency": "usd", "unit_amount": adspec.price_cents(b),
                                                   "product_data": {"name": f"{config.BRAND} product ad",
                                                                    "description": f"{config.ADS_SECONDS}-second ad "
                                                                    f"for {p.get('short_title', 'your product')}"}}}],
        success_url=f"{config.BASE_URL}/checkout/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=config.link(f"/ad/{token}"),
        metadata={"app": config.STRIPE_APP_TAG, "tier": "product_ad", "ref": token},
        expires_at=ends,
        managed_payments={"enabled": False},
    )
    return RedirectResponse(session.url, status_code=303)


def _paid(b, session_id: str, email: str | None) -> None:
    """A paid ad (Stripe webhook or dev checkout): files unlocked on its page, Nikko told at once."""
    if b["paid_at"]:
        return
    # upload_token = the ad page token, so the checkout success page finds its way back (app._after_payment)
    db.insert("orders", {"stripe_session_id": session_id, "tier": "product_ad", "price_cents": adspec.price_cents(b),
                         "email": email, "upload_token": b["token"], "created_at": db.iso()})
    db.update("ad_brands", b["id"], {"paid_at": db.iso(), "stage": "paid", "updated_at": db.iso()})
    from . import emailer
    emailer.alert("Product ad sold", f"{b['name']} bought its ad ({money(adspec.price_cents(b))}). "
                  f"Admin: {config.admin_link('/admin/ads')}", push=f"SOLD: product ad ({money(adspec.price_cents(b))})",
                  click=config.admin_link("/admin/ads"), priority="urgent", tags="moneybag,tada")


def stripe_paid(ref: str, session_id: str, email: str | None) -> str | None:
    """Called by the Stripe webhook for tier product_ad. Returns where to send the buyer."""
    b = adspec.get(ref)
    if not b:
        return None
    _paid(b, session_id, email)
    return config.link(f"/ad/{ref}?paid=1")


# ------------------------------------------------------------------ the PC: finished, fact-checked ads (2026-12-20)
@app.post("/api/ads/{bid}/finished", dependencies=[Depends(_worker)])
async def ad_finished(bid: int, ad: UploadFile = File(...), poster: UploadFile = File(...),
                      preview: UploadFile = File(...), music: str = Form(""), price_cents: int = Form(0),
                      variant: str = Form(""), price_from: str = Form(""), offer_cents: int = Form(0)):
    files = {"ad.mp4": await ad.read(), "poster.jpg": await poster.read(), "preview.gif": await preview.read()}
    why = adspec.upload_finished(bid, files, music, price_cents, variant, price_from == "1", offer_cents)
    if why:
        return JSONResponse({"ok": False, "error": why}, status_code=400)
    b = db.q1("SELECT contact_email, stage FROM ad_brands WHERE id=?", (bid,))
    return {"ok": True, "has_email": bool(b["contact_email"]), "stage": b["stage"]}


# ------------------------------------------------------------------ admin
@app.get("/admin/ads", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_ads(stage: str = ""):
    where, args = ("WHERE stage=?", (stage,)) if stage else ("WHERE stage NOT IN ('skipped','optout','expired')", ())
    rows = db.q(f"SELECT * FROM ad_brands {where} ORDER BY id DESC LIMIT 60", args)
    items = []
    for b in rows:
        p = json.loads(b["product_json"] or "{}")
        items.append({"b": b, "p": p, "price": adspec.price_text(p),
                      "was": adspec.money(p["compare_at"], p.get("currency") or "USD") if p.get("compare_at") else ""})
    reqs = db.q("SELECT r.*, a.name, a.token FROM ad_requests r JOIN ad_brands a ON a.id=r.brand_id "
                "WHERE r.status='new' ORDER BY r.id DESC LIMIT 40")
    skips = db.q("SELECT status, COUNT(*) AS n FROM ad_candidates WHERE status LIKE 'skip:%' GROUP BY status "
                 "ORDER BY n DESC")
    return page("admin_ads.html", items=items, s=adspec.summary(), reqs=reqs, skips=skips, stage=stage)


@app.get("/admin/ads/{bid}/plan.json", dependencies=[Depends(admin)])
def admin_ad_plan(bid: int):
    b = db.q1("SELECT plan_json FROM ad_brands WHERE id=?", (bid,))
    if not b:
        raise HTTPException(404)
    return Response(json.dumps(json.loads(b["plan_json"]), indent=2), media_type="application/json")


@app.post("/admin/ads/import", dependencies=[Depends(admin)])
def admin_ads_import(hosts: str = Form("")):
    n = adspec.import_hosts(hosts)
    return msg("Imported", f"{n} new store address(es) queued. They are read on the next passes.")


@app.post("/admin/ads/{bid}/skip", dependencies=[Depends(admin)])
def admin_ad_skip(bid: int):
    db.ex("UPDATE ad_brands SET stage='skipped', skip_reason='admin', updated_at=? WHERE id=?", (db.iso(), bid))
    return RedirectResponse("/admin/ads", status_code=303)


@app.post("/admin/ads/requests/{rid}/done", dependencies=[Depends(admin)])
def admin_ad_request_done(rid: int):
    db.ex("UPDATE ad_requests SET status='done', done_at=? WHERE id=?", (db.iso(), rid))
    return RedirectResponse("/admin/ads#requests", status_code=303)
