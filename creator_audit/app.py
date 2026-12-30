"""API server + pages: checkout, token upload, status, report, teaser, tracking, admin."""
from __future__ import annotations

import base64
import json
import secrets
import urllib.parse
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from markupsafe import escape

from . import config, csv_parser, db, emailer, local, narrative, outreach, tasks
from .report import env, render_html

app = FastAPI(title=config.PRODUCT_NAME, docs_url=None, redoc_url=None)
security = HTTPBasic()
PIXEL = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
PRICES = {"standard": config.PRICE_STANDARD, "premium": config.PRICE_PREMIUM, "unlock": config.PRICE_UNLOCK,
          "website": config.PRICE_WEBSITE, "website_pro": config.PRICE_WEBSITE_PRO}
WEBSITE_TIERS = ("website", "website_pro")
TIER_NAMES = {"standard": "Standard audit", "premium": "Premium plan", "unlock": "Full public-data audit",
              "website": "Website", "website_pro": "Done-for-you website"}


@app.on_event("startup")
def _startup():
    db.init()


def page(name: str, status: int = 200, **ctx) -> HTMLResponse:
    return HTMLResponse(env.get_template(name).render(prices=PRICES, **ctx), status_code=status)


def msg(title: str, body: str, status: int = 200) -> HTMLResponse:
    return page("message.html", status, title=title, body=body)


def money(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


env.filters["money"] = money


def et(iso_s: str | None) -> str:
    """A stored UTC timestamp as Nikko's local time, e.g. "Dec 8, 12:51 PM"."""
    from datetime import timedelta, timezone
    dt = db.parse_iso(iso_s) if iso_s else None
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001  (no tz database on this machine: plain EST)
        dt = dt.astimezone(timezone(timedelta(hours=-5)))
    return dt.strftime("%b %d, %I:%M %p").replace(" 0", " ")


env.filters["et"] = et


# ------------------------------------------------------------------ public pages
@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/audit")


@app.get("/audit", response_class=HTMLResponse)
def landing(tier: str = "", ref: str = ""):
    return page("landing.html", tier=tier, ref=ref)


@app.get("/healthz", include_in_schema=False)
def healthz(p: str = "", seen: str = ""):
    """p: the waiting page (reelkix.com/go/) names the preview someone opened. seen=1: they are reading the copy of
    their site it shows meanwhile, which is a visit. "go" = show them the real preview page instead of the copy."""
    out = {"ok": True}
    if p:
        try:
            local.record_link_open(p)
            b = local.link_preview(p)
            if local.copy_outdated(b) if b else p.startswith("/b/"):  # no such preview any more: the page says so
                out["go"] = True
            elif b and seen == "1":
                app_local.note_visit(b)
        except Exception:  # noqa: BLE001  counting never makes the server look down
            pass
    return out


# /privacy and /terms on reelkix.com are the main site's pages; the audit-specific ones live under /audit/
@app.get("/audit/privacy", response_class=HTMLResponse)
def privacy():
    return page("privacy.html")


@app.get("/audit/terms", response_class=HTMLResponse)
def terms():
    return page("terms.html")


# ------------------------------------------------------------------ checkout
def _teaser_by_token(tok: str):
    return db.q1("SELECT * FROM prospects WHERE teaser_token=?", (tok,)) if tok else None


@app.post("/checkout")
def checkout(tier: str = Form(...), ref: str = Form(""), email: str = Form(""), addon: str = Form("")):
    if tier not in PRICES or (tier == "unlock" and not (config.UNLOCK_ENABLED and _teaser_by_token(ref))):
        raise HTTPException(400, "Unknown product")
    if tier == "premium" and not config.PREMIUM_ENABLED:
        raise HTTPException(400, "Unknown product")
    if tier == "website_pro" and not config.WEBSITE_PRO_ENABLED:
        raise HTTPException(400, "Unknown product")
    # old domain add-on (+$49, DIY only). Since 2026-12-08 the web address is in the price (DOMAIN_INCLUDED) and
    # the owner picks a new .com or their own on the setup form, so there's nothing to add at checkout.
    addon = "domain" if (addon == "domain" and tier == "website" and config.DOMAIN_SETUP_ENABLED
                         and not config.DOMAIN_INCLUDED) else ""
    off, offer, b = 0, None, None  # the email offer, worked out here from what we emailed them (never taken from the form)
    if tier in WEBSITE_TIERS:
        b = local.get(ref)
        if not b or config.LOCAL_GATE != "paywall" or b["stage"] in ("paid", "optout"):
            raise HTTPException(400, "Unknown product")
        offer = local.email_offer(b) if tier == "website" else None
        off = offer["cents"] if offer else 0
        total = money(_tier_price(tier, b) + _addon_cents(addon) - off)
        what = f"{b['category']} in {b['city']}"
    # a mail filter that presses every button gets the Stripe page too, but isn't counted and nobody is alerted
    if b is not None and not local.robot_click(b, config.ROBOT_CLICK_S * (1 if b["first_visit_at"] else 2)):
        db.ex("UPDATE businesses SET checkout_at=COALESCE(checkout_at, ?) WHERE id=?", (db.iso(), b["id"]))
        emailer.alert(f"Checkout opened: {what}", f"A business opened the {total} "
                      f"checkout ({tier}{' + domain' if addon else ''}{', email offer' if off else ''}). "
                      f"Admin: {config.admin_link('/admin/local#activity')}",
                      push=f"Checkout opened: {what} ({total})",
                      click=config.link(f"/b/{ref}?staff=1"), priority="high", tags="shopping_cart",
                      actions=[("See their preview", config.link(f"/b/{ref}?staff=1")),
                               ("Sign-ups and sales", config.admin_link("/admin/local#activity"))])
    if config.DEV_CHECKOUT:
        sid = "dev_" + db.token(12)
        dest = fulfill(sid, tier, email or None, ref, addon, off)
        return RedirectResponse(dest, status_code=303)
    if not config.STRIPE_SECRET_KEY:
        return msg("Checkout is not open yet", f"Payments aren't switched on yet. Email {config.SUPPORT_EMAIL} and we'll help.", 503)
    import stripe
    stripe.api_key = config.STRIPE_SECRET_KEY
    coupon = _email_coupon(stripe, bool(offer and offer.get("holiday"))) if off else None
    extra = {"discounts": [{"coupon": coupon}]} if coupon else {}
    session = stripe.checkout.Session.create(
        mode="payment",
        line_items=[{"quantity": 1, "price_data": {"currency": "usd",
                                                   # no coupon (Stripe refused it): take the $50 off the line itself
                                                   "unit_amount": _tier_price(tier, b) - (0 if coupon else off),
                                                   "product_data": _product(tier, b)}}]
        + ([{"quantity": 1, "price_data": {"currency": "usd", "unit_amount": config.PRICE_DOMAIN_SETUP,
                                           "product_data": {"name": "New .com + setup",
                                                            "description": "We buy your new web address (first year "
                                                                           "included) and connect it to your site."}}}]
           if addon else []),
        success_url=f"{config.BASE_URL}/checkout/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=config.link(f"/b/{ref}") if tier in WEBSITE_TIERS else f"{config.BASE_URL}/audit",
        customer_email=email or None,
        metadata={"app": config.STRIPE_APP_TAG, "tier": tier, "ref": ref, "addon": addon, "off": str(off)},
        # websites: no refunds (Nikko 2026-12-09), said here right above the pay button
        custom_text={"submit": {"message": "All website sales are final, with no refunds. You see the preview before you "
                                           "buy, and you check your details before your site goes live. "
                                           "Websites and check-ups are advice, not a guarantee of rankings or sales."
                                if tier in WEBSITE_TIERS else
                                "Refunds: if your audit can't be built from your data we refund in full. "
                                "Otherwise email us within 14 days for a refund. Audits are advice, not a guarantee of growth."}},
        # The Reelkix account has Managed Payments on by default; app.reelkix.com and the site Payment Links turn it
        # off per session too (with it on, Stripe rejects custom_text and requires a product tax code).
        managed_payments={"enabled": False},
        **extra,
    )
    return RedirectResponse(session.url, status_code=303)


def _email_coupon(stripe, holiday: bool = False) -> str | None:
    """The Stripe coupon for the email offer, so their checkout shows $299, -$50, $249 ("Holiday price" through
    Dec 31, 2026-12-11). Made once, then reused; None if Stripe refuses (the key can't write coupons), and the checkout
    takes the $50 off the price instead."""
    if holiday:
        cid = f"reelkix_holiday_{config.EMAIL_OFFER_CENTS}"
        try:
            stripe.Coupon.retrieve(cid)
            return cid
        except Exception:  # noqa: BLE001
            pass
        try:
            stripe.Coupon.create(id=cid, amount_off=config.EMAIL_OFFER_CENTS, currency="usd", duration="once",
                                 name="Holiday price")
            return cid
        except Exception:  # noqa: BLE001
            return None
    cid = f"reelkix_email_off_{config.EMAIL_OFFER_CENTS}"
    try:
        stripe.Coupon.retrieve(cid)
        return cid
    except Exception:  # noqa: BLE001
        pass
    try:
        stripe.Coupon.create(id=cid, amount_off=config.EMAIL_OFFER_CENTS, currency="usd", duration="once",
                             name=f"${config.EMAIL_OFFER_CENTS // 100} off from our email")
        return cid
    except Exception:  # noqa: BLE001
        return None


def _off(md: dict) -> int:
    v = str(md.get("off") or "0")
    return int(v) if v.isdigit() and int(v) <= config.EMAIL_OFFER_CENTS else 0


def _tier_price(tier: str, b=None) -> int:
    """Full price in cents. A website is what this business was quoted (the January price test), else the list price."""
    return local.website_price(b) if tier == "website" and b is not None else PRICES[tier]


def google_stays(b, d: dict | None) -> str | None:
    """What a preview shows from Google and the buyer's own site can't have: Google's photos and reviews may only be
    shown live, never copied (places.py LIVE_ONLY). Stock photos are promised only where the site really gets them
    (local.stock_photos has none for a vet or a chiropractor); d = their live details, None when Google can't be read."""
    if b is None:
        return None
    if b["site_json"]:  # a redesign keeps their own photos
        return "Review quotes the preview shows from Google stay on Google."
    if d and local.preview_pictures(b, d) == "listing":
        return "Photos and review quotes the preview shows from Google stay on Google; your site starts with stock photos."
    return "Photos and review quotes the preview shows from Google stay on Google."


def _type_of(b) -> dict | None:
    """Their kind of business from Google, for google_stays. A checkout never fails on it."""
    try:
        return local.lite_details(b)
    except Exception:  # noqa: BLE001
        return None


def _product(tier: str, b=None) -> dict:
    """What the buyer sees on the Stripe page. Websites are sold to local businesses, so no "Creator Audit" there."""
    web = config.DOMAIN_INCLUDED
    if tier == "website":
        stays = google_stays(b, None if b is None or b["site_json"] else _type_of(b))  # said before they pay
        return {"name": f"{config.BRAND} business website" + (" + your web address" if web else ""),
                "description": ("Your website from the preview, live today once you confirm your details. Your web address "
                                "comes next: a new .com we buy and connect (first year included), or your own, with the "
                                "steps for your domain company."
                                if web else
                                "Your website from the preview, live today once you confirm your details.")
                + (f" {stays}" if stays else "")}
    if tier == "website_pro":
        return {"name": f"{config.BRAND} done-for-you business website",
                "description": ("We write it, set up your photos, set up your web address (a new .com or your own) and "
                                "tidy your Google profile. " if web else
                                "We write it, set up your photos, connect your domain and tidy your Google profile. ")
                + f"Ready within {config.WEBSITE_PRO_DAYS} business days after you send your details. We email you the "
                  "steps only you can do, like adding us as a manager on your Google profile."}
    return {"name": f"{config.PRODUCT_NAME} — {TIER_NAMES[tier]}"}


def _addon_cents(addon: str | None) -> int:
    return config.PRICE_DOMAIN_SETUP if addon == "domain" else 0


def fulfill(session_id: str, tier: str, email: str | None, ref: str, addon: str = "", off: int = 0) -> str:
    """Create the order once per paid session. Returns where to send the buyer."""
    existing = db.q1("SELECT * FROM orders WHERE stripe_session_id=?", (session_id,))
    if existing:
        return _after_payment(existing)
    if tier == "product_ad":
        from . import app_ads
        return app_ads.stripe_paid(ref, session_id, email) or "/"
    if tier in WEBSITE_TIERS:
        return _fulfill_website(session_id, email, ref, tier, addon if tier == "website" else "",
                                off if tier == "website" else 0)
    teaser = _teaser_by_token(ref)
    oid = db.insert("orders", {"stripe_session_id": session_id, "tier": tier, "price_cents": PRICES[tier],
                               "email": email, "upload_token": db.token(), "teaser_id": teaser["id"] if teaser else None,
                               "created_at": db.iso()})
    if teaser:
        outreach.advance(teaser["id"], "paid", "paid_at")
    order = db.q1("SELECT * FROM orders WHERE id=?", (oid,))
    from . import emailer
    sales = config.admin_link("/admin/local#sales")
    emailer.alert(f"{config.PRODUCT_NAME} sold: {TIER_NAMES.get(tier, tier)}",
                  f"Order {oid}, {money(PRICES[tier])}, buyer {email or 'no email'}. {'The report runs by itself; check and release the video within ' + str(config.VIDEO_PROMISE_DAYS) + ' days.' if tier == 'premium' else 'Runs by itself.'} {sales}",
                  push=f"SOLD: {config.PRODUCT_NAME} {TIER_NAMES.get(tier, tier)} ({money(PRICES[tier])})",
                  click=sales, priority="urgent", tags="moneybag,tada", actions=[("Open sales", sales)])
    if tier == "unlock":
        db.insert("jobs", {"kind": "unlock", "tier": "unlock", "order_id": oid, "teaser_id": teaser["id"],
                           "channel_id": teaser["channel_id"], "channel_title": teaser["channel_title"], "email": email,
                           "status": "queued", "report_token": db.token(), "created_at": db.iso()})
        db.update("orders", oid, {"token_used": 1})
    elif email:
        from . import emailer
        link = config.link(f"/upload/{order['upload_token']}")
        try:
            emailer.send("upload_link", email, "Next step: upload your YouTube Studio export",
                         f'<p>Thanks for your order. Upload your channel data here (link works once, no account needed):</p>'
                         f'<p><a href="{link}">{link}</a></p>',
                         f"Thanks for your order. Upload your channel data here: {link}", order_id=oid)
        except Exception:  # noqa: BLE001
            pass
    return _after_payment(db.q1("SELECT * FROM orders WHERE id=?", (oid,)))


def _fulfill_website(session_id: str, email: str | None, ref: str, tier: str = "website", addon: str = "",
                     off: int = 0) -> str:
    b = local.get(ref)
    pro = tier == "website_pro"
    addon = "domain" if addon == "domain" else None
    oid = db.insert("orders", {"stripe_session_id": session_id, "tier": tier,
                               "price_cents": _tier_price(tier, b) + _addon_cents(addon) - off, "addon": addon,
                               "email": email, "upload_token": db.token(), "business_id": b["id"] if b else None,
                               "created_at": db.iso()})
    if b:
        db.update("businesses", b["id"], {"stage": "paid", "paid_at": db.iso(), "expires_at": None, "updated_at": db.iso()})
    db.insert("sites", {"business_id": b["id"] if b else None, "order_id": oid, "status": "setup",
                        "plan": "pro" if pro else "diy", "created_at": db.iso()})
    order = db.q1("SELECT * FROM orders WHERE id=?", (oid,))
    from . import emailer
    link = config.link(f"/site-setup/{order['upload_token']}")
    if email:
        intro = ("Thanks! Send us your details and anything you'd like on the site (links to your logo and photos, your "
                 f"domain). We'll finish it, connect your domain and tidy your Google profile within {config.WEBSITE_PRO_DAYS} "
                 "business days, and email you the steps only you can do:"
                 if pro else "Thanks! Confirm your details and your site goes live right away:")
        try:
            emailer.send("upload_link", email, "Next step: confirm your website details",
                         f'<p>{intro}</p><p><a href="{link}">{link}</a></p>', f"{intro} {link}", order_id=oid)
        except Exception:  # noqa: BLE001
            pass
    what = f"{b['category']} in {b['city']}" if b else "business"
    total = money(_tier_price(tier, b) + _addon_cents(addon) - off)
    if off:
        total += f", {money(off)} email offer"
    sales = config.admin_link("/admin/local#sales")
    sold = dict(click=sales, priority="urgent", tags="moneybag,tada", actions=[("Open sales", sales)])
    if pro:
        emailer.alert(f"Done-for-you website sold ({what})",
                      f"Order {oid}, {total}, buyer {email or 'no email'}.\n"
                      f"Promised within {config.WEBSITE_PRO_DAYS} business days. Setup link: {link}\n"
                      f"Their answers arrive at that link; edit the site and set their domain: {sales}",
                      push=f"SOLD: done-for-you website, {what} ({total})", **sold)
    else:
        emailer.alert(f"Website sold ({what})",
                      f"Order {oid}, {total}{' incl. new .com + setup' if addon else ''}, buyer {email or 'no email'}.\n"
                      + ("They pick their new web address on the setup form; you get a push with it. Buy and connect "
                         f"it, then tap Approve in Sales: {sales}" if addon else
                         "They pick a new .com (you buy it by hand) or their own address on the setup form; you get a "
                         f"push with it, then tap Approve in Sales: {sales}" if config.DOMAIN_INCLUDED else
                         "Nothing to do: they confirm their details and the site goes live by itself."),
                      push=f"SOLD: website, {what} ({total})" + (" + new .com" if addon else ""), **sold)
    return _after_payment(order)


def _after_payment(order) -> str:
    if order["tier"] == "product_ad":  # spec product ads (app_ads.py): upload_token holds the ad page token
        return config.link(f"/ad/{order['upload_token']}?paid=1")
    if order["tier"] in WEBSITE_TIERS:
        site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],))
        return f"/s/{site['slug']}" if site and site["status"] == "live" else f"/site-setup/{order['upload_token']}"
    if order["tier"] == "unlock":
        job = db.q1("SELECT report_token FROM jobs WHERE order_id=?", (order["id"],))
        return f"/status/{job['report_token']}"
    if order["token_used"]:
        job = db.q1("SELECT report_token FROM jobs WHERE order_id=?", (order["id"],))
        return f"/status/{job['report_token']}" if job else "/audit"
    return f"/upload/{order['upload_token']}"


@app.get("/checkout/success")
def checkout_success(session_id: str):
    order = db.q1("SELECT * FROM orders WHERE stripe_session_id=?", (session_id,))
    if order:
        return RedirectResponse(_after_payment(order), status_code=303)
    import stripe
    stripe.api_key = config.STRIPE_SECRET_KEY
    s = json.loads(str(stripe.checkout.Session.retrieve(session_id)))  # a plain dict in every stripe version
    md = s.get("metadata") or {}
    if md.get("app") != config.STRIPE_APP_TAG:
        return msg("Not found", "We couldn't find that order.", 404)
    if s.get("payment_status") != "paid":
        return msg("Payment pending", "We haven't received confirmation from Stripe yet. Refresh in a minute.")
    email = (s.get("customer_details") or {}).get("email")
    return RedirectResponse(fulfill(s["id"], md.get("tier", "standard"), email, md.get("ref", ""), md.get("addon", ""),
                                    _off(md)), status_code=303)


@app.post("/webhooks/resend")
async def resend_webhook(request: Request):
    from . import emailer
    if not config.RESEND_WEBHOOK_SECRET:
        raise HTTPException(404)
    body = await request.body()
    if not emailer.webhook_ok(config.RESEND_WEBHOOK_SECRET, request.headers, body):
        raise HTTPException(400, "bad signature")
    return emailer.on_mail_event(json.loads(body))


@app.post("/stripe/webhook")
async def stripe_webhook(request: Request, stripe_signature: str = Header(None)):
    import stripe
    payload = await request.body()
    try:
        stripe.Webhook.construct_event(payload, stripe_signature, config.STRIPE_WEBHOOK_SECRET)  # checks the signature
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "bad signature")
    event = json.loads(payload)  # plain dicts: newer stripe objects have no .get() and paid orders were lost (2026-12-16)
    obj = event["data"]["object"]
    md = obj.get("metadata") or {}
    if event["type"] in ("checkout.session.completed", "checkout.session.async_payment_succeeded") and obj.get("payment_status") == "paid":
        if md.get("app") != config.STRIPE_APP_TAG:
            return {"ok": True, "ignored": "not an audit/website checkout"}  # Payment Links for other products
        email = (obj.get("customer_details") or {}).get("email")
        fulfill(obj["id"], md.get("tier", "standard"), email, md.get("ref", ""), md.get("addon", ""), _off(md))
    elif event["type"] == "charge.refunded":
        pi = obj.get("payment_intent")
        if pi:
            sessions = stripe.checkout.Session.list(payment_intent=pi, limit=1)
            for s in sessions.data:
                db.ex("UPDATE orders SET status='refunded' WHERE stripe_session_id=?", (s.id,))
    return {"ok": True}


def reconcile_paid(days: int = 5) -> dict:
    """Every pass (tasks.py): a paid Stripe checkout of ours without an order gets its order now, whatever went wrong with
    Stripe's message to us (server asleep, a bug like 2026-12-16) and with the page after paying."""
    if not config.STRIPE_SECRET_KEY:
        return {"skipped": "no STRIPE_SECRET_KEY"}
    import stripe
    stripe.api_key = config.STRIPE_SECRET_KEY
    now, stats = int(db.now().timestamp()), {"paid": 0, "recovered": 0}
    for s in stripe.checkout.Session.list(limit=100, status="complete", created={"gte": now - days * 86400}).auto_paging_iter():
        s = json.loads(str(s))
        md = s.get("metadata") or {}
        if md.get("app") != config.STRIPE_APP_TAG or s.get("payment_status") != "paid":
            continue
        stats["paid"] += 1
        if now - (s.get("created") or 0) < 900 or db.q1("SELECT 1 FROM orders WHERE stripe_session_id=?", (s["id"],)):
            continue  # just now: the webhook and the page after paying come first
        fulfill(s["id"], md.get("tier", "standard"), (s.get("customer_details") or {}).get("email"), md.get("ref", ""),
                md.get("addon", ""), _off(md))
        stats["recovered"] += 1
    return stats


# ------------------------------------------------------------------ upload
@app.get("/upload/{tok}", response_class=HTMLResponse)
def upload_form(tok: str):
    order = db.q1("SELECT * FROM orders WHERE upload_token=?", (tok,))
    if not order:
        return msg("Link not found", "This upload link isn't valid. Check the email we sent you.", 404)
    if order["token_used"]:
        return RedirectResponse(_after_payment(order), status_code=303)
    return page("upload.html", order=order, error=None, form={})


@app.post("/upload/{tok}", response_class=HTMLResponse)
async def upload_submit(tok: str, channel_url: str = Form(...), email: str = Form(""), file: UploadFile = File(...),
                        niche: str = Form(""), capacity: str = Form(""), goal: str = Form(""), notes: str = Form("")):
    order = db.q1("SELECT * FROM orders WHERE upload_token=?", (tok,))
    if not order:
        return msg("Link not found", "This upload link isn't valid.", 404)
    if order["token_used"]:
        return RedirectResponse(_after_payment(order), status_code=303)
    form = {"channel_url": channel_url, "email": email, "niche": niche, "capacity": capacity, "goal": goal, "notes": notes}
    email = (email or order["email"] or "").strip()

    def fail(err):
        return page("upload.html", 400, order=order, error=err, form=form)

    cu = channel_url.strip()
    if not ("youtube.com/" in cu or cu.startswith("@") or cu.startswith("UC")):
        return fail("Paste your channel link, like https://www.youtube.com/@yourname")
    if not outreach.EMAIL_RE.match(email):
        return fail("Enter the email address where we should send your report.")
    if order["tier"] == "premium" and not (niche.strip() and capacity.strip() and goal.strip()):
        return fail("Fill in the goals form so we can build your plan.")
    raw = await file.read()
    if len(raw) > 20 * 1024 * 1024:
        return fail("That file is over 20 MB — it doesn't look like a Studio export.")
    try:
        parsed = csv_parser.parse(file.filename or "", raw)
    except csv_parser.UploadError as e:
        return fail(str(e))

    # kept in the database until the worker has read it (the free host's disk is wiped on restart)
    path = db.put_blob(f"upload/{order['id']}_{secrets.token_hex(6)}{Path(file.filename or 'x.csv').suffix or '.csv'}", raw)
    goals = json.dumps({"niche": niche, "posting_capacity": capacity, "goal": goal, "notes": notes}) if order["tier"] == "premium" else None
    rtok = db.token()
    db.insert("jobs", {"kind": "audit", "tier": order["tier"], "order_id": order["id"], "channel_url": cu,
                       "email": email, "csv_path": path, "goals_json": goals, "status": "queued",
                       "report_token": rtok, "created_at": db.iso()})
    db.update("orders", order["id"], {"token_used": 1, "email": email})
    return RedirectResponse(f"/status/{rtok}?w={len(parsed.warnings)}", status_code=303)


# ------------------------------------------------------------------ status + report
@app.get("/status/{rtok}", response_class=HTMLResponse)
def status(rtok: str):
    job = db.q1("SELECT * FROM jobs WHERE report_token=?", (rtok,))
    if not job:
        return msg("Not found", "We couldn't find that audit.", 404)
    if job["status"] == "done":
        return RedirectResponse(f"/r/{rtok}", status_code=303)
    if job["status"] == "deleted":
        return msg("Report removed", "This report's data was deleted.", 410)
    ahead = db.q1("SELECT COUNT(*) n FROM jobs WHERE status IN ('queued','running') AND id<?", (job["id"],))["n"]
    return page("status.html", job=job, ahead=ahead)


def _load_audit(job) -> dict | None:
    a = db.q1("SELECT * FROM audit_log WHERE job_id=? ORDER BY id DESC LIMIT 1", (job["id"],))
    if not a or not a["metrics_json"]:
        return None
    from . import scoring
    m = json.loads(a["metrics_json"])
    return {"metrics": m, "subscores": json.loads(a["subscores_json"]), "score": int(a["score"]),
            "narrative": json.loads(a["narrative_json"]), "problems": scoring.problems(m, json.loads(a["subscores_json"])),
            "created_at": a["created_at"]}


def _video_for(job_id: int):
    v = db.q1("SELECT * FROM video_jobs WHERE job_id=? AND status='done' ORDER BY id DESC LIMIT 1", (job_id,))
    return f"/v/{v['id']}.mp4" if v else None


@app.get("/r/{rtok}", response_class=HTMLResponse)
def report_page(rtok: str):
    job = db.q1("SELECT * FROM jobs WHERE report_token=? AND kind!='teaser'", (rtok,))
    if not job or job["status"] != "done":
        return RedirectResponse(f"/status/{rtok}") if job else msg("Not found", "We couldn't find that report.", 404)
    audit = _load_audit(job)
    if not audit:
        return msg("Report removed", "This report's data was deleted.", 410)
    vj = db.q1("SELECT * FROM video_jobs WHERE job_id=? AND kind='walkthrough' ORDER BY id DESC LIMIT 1", (job["id"],))
    from .video import due_date
    return HTMLResponse(render_html(dict(job), audit, video=_video_for(job["id"]), pdf=f"/r/{rtok}/pdf",
                                    prices=PRICES, teaser=False,
                                    video_due=due_date(vj) if vj and vj["status"] != "failed" else None))


@app.get("/r/{rtok}/pdf")
def report_pdf(rtok: str):
    job = db.q1("SELECT * FROM jobs WHERE report_token=? AND kind!='teaser' AND status='done'", (rtok,))
    if not job:
        raise HTTPException(404)
    p = config.REPORT_DIR / f"{rtok}.pdf"
    if not p.exists():  # rebuilt from the stored audit when the host's disk was reset
        audit = _load_audit(job)
        if not audit:
            raise HTTPException(410)
        from . import report
        report.render_pdf(dict(job), audit, p)
    return FileResponse(p, media_type="application/pdf", filename="channel-audit.pdf")


@app.get("/t/{tok}", response_class=HTMLResponse)
def teaser_page(tok: str, staff: str = ""):
    p = _teaser_by_token(tok)
    if not p:
        return msg("Not found", "This teaser link isn't valid.", 404)
    exp = outreach.page_ends(p)  # the day our last email names
    job = db.q1("SELECT * FROM jobs WHERE id=?", (p["teaser_job_id"],)) if p["teaser_job_id"] else None
    audit = _load_audit(job) if job and job["status"] == "done" else None
    if not audit or (exp and exp < db.now()):
        return msg("This teaser has expired", f"Free teasers are kept for {config.TEASER_EXPIRY_DAYS} days. "
                   f"<a href='/audit'>Get a full audit</a> any time.", 410)
    if staff != "1" and p["emails_sent"]:  # the visit stops follow-ups (pitch emails carry no click redirect now)
        outreach.advance(p["id"], "clicked", "clicked_at")
    audit = narrative.current_teaser(audit)
    resp = HTMLResponse(render_html(dict(job), audit, video=_video_for(job["id"]), teaser=True, teaser_token=tok,
                                    prices=PRICES, unlock_enabled=config.UNLOCK_ENABLED))
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


@app.get("/v/{vid}.mp4")
def video(vid: int):
    v = db.q1("SELECT * FROM video_jobs WHERE id=? AND status='done'", (vid,))
    data = db.get_blob(v["output_path"]) if v and v["output_path"] else None
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="video/mp4", headers={"Cache-Control": "private, max-age=86400"})


# ------------------------------------------------------------------ tracking + unsubscribe
@app.get("/o/{tok}.gif")
def open_pixel(tok: str):
    e = db.q1("SELECT * FROM emails WHERE token=?", (tok,))
    if e:
        db.ex("UPDATE emails SET opened_at=COALESCE(opened_at, ?) WHERE id=?", (db.iso(), e["id"]))
        if e["prospect_id"]:
            outreach.advance(e["prospect_id"], "opened", "opened_at")
    return Response(PIXEL, media_type="image/gif", headers={"Cache-Control": "no-store"})


def _safe_target(u: str) -> str:
    host = urllib.parse.urlparse(u).netloc.lower()
    ok_hosts = {urllib.parse.urlparse(config.BASE_URL).netloc.lower(), "reelkix.com", "www.reelkix.com", "app.reelkix.com",
                *config.CLIP_PAGE_HOSTS}  # private clip sample pages
    return u if host in ok_hosts else config.BASE_URL


@app.get("/c/{tok}")
def click(tok: str, u: str):
    e = db.q1("SELECT * FROM emails WHERE token=?", (tok,))
    if e:
        db.ex("UPDATE emails SET clicked_at=COALESCE(clicked_at, ?), opened_at=COALESCE(opened_at, ?) WHERE id=?",
              (db.iso(), db.iso(), e["id"]))
        if e["prospect_id"]:
            outreach.advance(e["prospect_id"], "clicked", "clicked_at")
            db.ex("UPDATE prospects SET opened_at=COALESCE(opened_at, ?) WHERE id=?", (db.iso(), e["prospect_id"]))
    return RedirectResponse(_safe_target(u), status_code=302)


@app.get("/u/{tok}", response_class=HTMLResponse)
def unsubscribe_form(tok: str):
    """Opening the link changes nothing: mail filters open every link in an email, and each of those counted as a person
    asking us to stop (until 2026-12-30). The button does it, and so does the mail program's own Unsubscribe (a POST)."""
    if not db.q1("SELECT 1 FROM emails WHERE token=?", (tok,)):
        return msg("Unsubscribe", "That link isn't valid, but you can email us and we'll remove you.", 404)
    return msg("Unsubscribe", '<form method="post"><button class="btn">Yes, stop the emails</button></form>')


@app.post("/u/{tok}", response_class=HTMLResponse)
def unsubscribe(tok: str):
    email = outreach.unsubscribe(tok)
    if not email:
        return msg("Unsubscribe", "That link isn't valid, but you can email us and we'll remove you.", 404)
    return msg("You're unsubscribed", f"{escape(email)} won't get any more of these emails from {config.BRAND}.")


# ------------------------------------------------------------------ data deletion
@app.get("/delete-my-data", response_class=HTMLResponse)
def delete_form():
    return page("delete.html", done=None)


@app.post("/delete-my-data", response_class=HTMLResponse)
def delete_submit(email: str = Form(""), report_link: str = Form("")):
    rtok = report_link.rstrip("/").split("/")[-1] if report_link else ""
    jobs = []
    if rtok:
        jobs = db.q("SELECT * FROM jobs WHERE report_token=?", (rtok,))
    if not jobs:
        return page("delete.html", 400, done=False)
    for j in jobs:
        _never_email(j["email"], j["channel_id"])
        for other in db.q("SELECT * FROM jobs WHERE lower(email)=lower(?) AND id!=?", (j["email"] or "", j["id"])):
            _never_email(None, other["channel_id"])
            _purge_job(other)
        _purge_job(j)
    if outreach.EMAIL_RE.match(email.strip()):
        _never_email(email, None)
    db.insert("deletion_requests", {"report_token": rtok, "created_at": db.iso()})  # no address: it's on the dnc list
    return page("delete.html", done=True)


def _never_email(email: str | None, channel_id: str | None) -> None:
    """Deleted on request: the address and the channel ID stay on the do-not-email list, so we don't write again."""
    for e, ch in ((email, None), (None, channel_id)):
        if (e or ch) and not emailer.is_dnc(e, ch):
            db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (e.strip().lower() if e else None, ch, "deleted their data", db.iso()))


# every table with rows about one audit; what stays is the order (our payment record) and the do-not-email entry
PURGE_TABLES = ("audit_log", "advice", "outcome_checks", "followups", "video_jobs", "emails")


def _purge_job(j) -> None:
    """Delete an audit: numbers, advice, uploaded file, PDF, video, channel name, the 30/60/90-day checks and our email
    log. The job row stays as an empty shell, so the old report link can say that the report was removed."""
    if j["csv_path"]:
        db.del_blob(j["csv_path"])
    if j["report_token"]:
        (config.REPORT_DIR / f"{j['report_token']}.pdf").unlink(missing_ok=True)
    for v in db.q("SELECT output_path FROM video_jobs WHERE job_id=?", (j["id"],)):
        if v["output_path"]:
            db.del_blob(v["output_path"])
    for t in PURGE_TABLES:
        db.ex(f"DELETE FROM {t} WHERE job_id=?", (j["id"],))
    if j["order_id"]:
        db.ex("DELETE FROM emails WHERE order_id=?", (j["order_id"],))
    db.ex("UPDATE jobs SET channel_url=NULL, channel_id=NULL, channel_title=NULL, csv_path=NULL, goals_json=NULL, "
          "email=NULL, error=NULL, status=CASE WHEN status='done' THEN 'done' ELSE 'deleted' END WHERE id=?", (j["id"],))
    order = db.q1("SELECT teaser_id FROM orders WHERE id=?", (j["order_id"],)) if j["order_id"] else None
    for p in db.q("SELECT * FROM prospects WHERE id IN (?,?) OR channel_id=?",
                  (j["teaser_id"] or 0, (order["teaser_id"] if order else None) or 0, j["channel_id"] or "")):
        # we also sent this channel a free report: that one goes too
        _never_email(p["contact_email"], p["channel_id"])
        db.update("prospects", p["id"], {"stage": "unsubscribed", "channel_title": None, "contact_email": None,
                                         "contact_source": None, "subscribers": None, "recent_median": None,
                                         "earlier_median": None, "teaser_score": None, "teaser_job_id": None,
                                         "updated_at": db.iso()})
        db.ex("DELETE FROM emails WHERE prospect_id=?", (p["id"],))
        tj = db.q1("SELECT * FROM jobs WHERE id=?", (p["teaser_job_id"],)) if p["teaser_job_id"] else None
        if tj and tj["id"] != j["id"]:
            _purge_job(tj)


# ------------------------------------------------------------------ mascot render worker API
def _worker(x_worker_key: str = Header("")):
    if not config.VIDEO_WORKER_KEY or not secrets.compare_digest(x_worker_key, config.VIDEO_WORKER_KEY):
        raise HTTPException(401)


@app.post("/api/video-jobs/claim", dependencies=[Depends(_worker)])
def video_claim():
    row = db.q1("UPDATE video_jobs SET status='claimed', claimed_at=? WHERE id=(SELECT id FROM video_jobs "
                "WHERE status='pending' ORDER BY kind='walkthrough' DESC, id LIMIT 1) AND status='pending' RETURNING *",
                (db.iso(),))
    db.conn().commit()
    return dict(row) if row else {}


@app.post("/api/video-jobs/{vid}/done", dependencies=[Depends(_worker)])
async def video_done(vid: int, file: UploadFile = File(...)):
    from .video import hold
    hold(vid, db.put_blob(f"video/{vid}.mp4", await file.read()))
    return {"ok": True}


# ------------------------------------------------------------------ admin
def admin(creds: HTTPBasicCredentials = Depends(security)):
    ok = secrets.compare_digest(creds.username, config.ADMIN_USER) and secrets.compare_digest(creds.password, config.ADMIN_PASSWORD)
    if not ok:
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})


@app.get("/admin", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_home():
    jobs = db.q("SELECT * FROM jobs WHERE kind!='teaser' ORDER BY id DESC LIMIT 50")
    flagged = db.q("SELECT * FROM jobs WHERE status IN ('flagged','failed') ORDER BY id DESC LIMIT 50")
    videos = db.q("SELECT v.id, v.kind, v.created_at, j.report_token, j.channel_title FROM video_jobs v "
                  "JOIN jobs j ON j.id=v.job_id WHERE v.status='review' ORDER BY v.id")
    tokens = db.q1("SELECT COUNT(*) n, AVG(input_tokens) ti, AVG(output_tokens) tout FROM audit_log WHERE model!='template'")
    return page("admin.html", stats=tasks.weekly_stats(), lifetime=tasks.weekly_stats(36500), jobs=jobs, flagged=flagged, videos=videos,
                grades=tasks.advice_grades(), tokens=tokens, cfg=config)


@app.get("/admin/videos/{vid}.mp4", dependencies=[Depends(admin)])
def admin_video(vid: int):
    """Watch a held walkthrough before it goes out."""
    v = db.q1("SELECT output_path FROM video_jobs WHERE id=?", (vid,))
    data = db.get_blob(v["output_path"]) if v and v["output_path"] else None
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.post("/admin/videos/{vid}/release", dependencies=[Depends(admin)])
def admin_video_release(vid: int, again: str = Form("")):
    """A person watched it: email it to the customer, or have it made again."""
    from . import video as walkthrough
    (walkthrough.make_again if again else walkthrough.release)(vid)
    return RedirectResponse("/admin#videos", status_code=303)


@app.post("/admin/jobs/{jid}/retry", dependencies=[Depends(admin)])
def admin_retry(jid: int):
    db.update("jobs", jid, {"status": "queued", "attempts": 0, "error": None})
    return RedirectResponse("/admin", status_code=303)


@app.get("/admin/queue", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_queue(stage: str = "review"):
    stages = {"review": "('teaser_built','contact_found')", "approved": "('approved')",
              "emailed": "('emailed','opened','clicked')", "paid": "('paid')", "scanned": "('scanned')",
              "skipped": "('skipped','unsubscribed')"}
    where = stages.get(stage, stages["review"])
    rows = db.q(f"SELECT p.*, a.narrative_json FROM prospects p LEFT JOIN audit_log a ON a.job_id=p.teaser_job_id "
                f"WHERE p.stage IN {where} ORDER BY p.updated_at DESC LIMIT 200")
    items = []
    for r in rows:
        d = dict(r)
        nar = json.loads(r["narrative_json"]) if r["narrative_json"] else {}
        d["problem"] = (nar.get("problems") or [{}])[0].get("title")
        items.append(d)
    counts = {k: db.q1(f"SELECT COUNT(*) n FROM prospects WHERE stage IN {v}")["n"] for k, v in stages.items()}
    dnc = db.q("SELECT * FROM dnc ORDER BY id DESC LIMIT 100")
    return page("admin_queue.html", items=items, stage=stage, counts=counts, funnel=outreach.funnel(), dnc=dnc, cfg=config)


@app.post("/admin/prospects/{pid}/contact", dependencies=[Depends(admin)])
def admin_contact(pid: int, email: str = Form(...), source: str = Form(...), approve: str = Form("")):
    try:
        outreach.set_contact(pid, email, source, approve=bool(approve))
    except ValueError as e:
        return msg("Couldn't save contact", str(e), 400)
    return RedirectResponse("/admin/queue", status_code=303)


@app.post("/admin/prospects/{pid}/approve", dependencies=[Depends(admin)])
def admin_approve(pid: int):
    outreach.approve(pid)
    return RedirectResponse("/admin/queue", status_code=303)


@app.post("/admin/prospects/{pid}/skip", dependencies=[Depends(admin)])
def admin_skip(pid: int):
    outreach.skip(pid)
    return RedirectResponse("/admin/queue", status_code=303)


@app.post("/admin/import", response_class=HTMLResponse, dependencies=[Depends(admin)])
async def admin_import(file: UploadFile = File(...), source: str = Form("lead source import")):
    res = outreach.import_leads(await file.read(), source)
    return msg("Import finished", f"Added {res['added']}, updated {res['updated']}.<br>"
               + "<br>".join(str(escape(e)) for e in res["errors"][:50]))


@app.post("/admin/add-channel", dependencies=[Depends(admin)])
def admin_add_channel(channel: str = Form(...), niche: str = Form("manual")):
    try:
        outreach.add_channel(channel, niche)
    except Exception as e:  # noqa: BLE001
        return msg("Couldn't add channel", str(e), 400)
    return RedirectResponse("/admin/queue?stage=scanned", status_code=303)


@app.post("/admin/scan", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_scan(searches: int = Form(5)):
    return msg("Scan finished", json.dumps(outreach.daily_scan(searches)))


@app.post("/admin/send", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_send():
    return msg("Send run finished", json.dumps(outreach.send_due(ignore_hours=True)))


@app.post("/admin/dnc", dependencies=[Depends(admin)])
def admin_dnc(email: str = Form(""), channel_id: str = Form(""), reason: str = Form("manual")):
    if email or channel_id:
        db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
              (email.lower() or None, channel_id or None, reason, db.iso()))
        if channel_id:
            db.ex("UPDATE prospects SET stage='unsubscribed' WHERE channel_id=?", (channel_id,))
        if email:
            db.ex("UPDATE prospects SET stage='unsubscribed' WHERE lower(contact_email)=lower(?)", (email,))
    return RedirectResponse("/admin/queue?stage=skipped", status_code=303)


from . import app_local  # noqa: E402,F401  (registers local-business routes)
from . import app_clips  # noqa: E402,F401  (registers podcast clip outreach routes)
from . import app_ads  # noqa: E402,F401  (registers spec product ad routes)
from . import app_social  # noqa: E402,F401  (registers the hand-sent messages page)
