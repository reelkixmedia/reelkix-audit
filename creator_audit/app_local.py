"""Routes for the Local Business Scanner: self-serve free preview, check-up preview, mock site, opt-out,
website purchase (DIY or done-for-you) -> owner setup form -> live site (+ static copy on Netlify),
1-page getting-seen plan (PDF) for buyers, and the admin pages."""
from __future__ import annotations

import json
import re
from datetime import timedelta

from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from markupsafe import escape

from . import assistant, config, db, domains, emailer, local, outreach, scenes, sitepub
from .app import PRICES, admin, app, env, google_stays, msg, page

_WEB_ORDER = "SELECT * FROM orders WHERE upload_token=? AND tier IN ('website','website_pro')"


def _site_ctx_from_details(d: dict, theme: dict) -> dict:
    return {"name": d["name"], "phone": d.get("phone"), "address": d.get("address"), "city": d["postal"].get("city"),
            "maps_uri": d.get("maps_uri"), "hours": d.get("hours"), "services": theme["services"],
            "tagline": theme["tagline"], "blurb": theme["blurb"], "type_label": d.get("type_label"), "email": None}


def _live_business(token: str, view: bool = False):
    b = local.get(token)
    if not b:
        return None, None, msg("Not found", "This preview link isn't valid.", 404)
    if local.is_expired(b):
        return None, None, msg("This preview has expired",
                               f"Previews are kept for {config.MOCK_EXPIRY_DAYS} days. Email {config.SUPPORT_EMAIL} "
                               "if you'd still like a website.", 410)
    try:
        d = local.live_details(b, view=view)
    except Exception:  # noqa: BLE001  (Places cap reached or outage)
        d = None
    if not d:  # Google's monthly full calls are used up: their name and trade still open the page
        d = local.lite_details(b)
        d = d and {**d, "phone": local.known_phone(b), "name_only": True}
    if not d:
        return None, None, msg("Not available", "We couldn't load this business's details right now. Try again later.", 503)
    return b, d, None


def _noindex(resp: HTMLResponse) -> HTMLResponse:
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


# ------------------------------------------------------------------ self-serve free preview
def client_ip(request: Request) -> str:
    # reelkix.com (Netlify) proxies to this server: Netlify passes the visitor's IP in its own header
    ip = request.headers.get("x-nf-client-connection-ip") or (request.headers.get("x-forwarded-for") or "").split(",")[0]
    return (ip.strip() or (request.client.host if request.client else "") or "unknown")[:64]


@app.get("/website-preview", response_class=HTMLResponse)
def self_serve_form(name: str = "", city: str = ""):
    return page("self_serve.html", f={"name": name, "city": city}, results=None, error=None)


@app.post("/website-preview/search", response_class=HTMLResponse)
def self_serve_search(request: Request, name: str = Form(""), city: str = Form("")):
    f = {"name": name, "city": city}
    if len(name.strip()) < 2 or len(city.strip()) < 2:
        return page("self_serve.html", 400, f=f, results=None, error="Enter your business name and your city.")
    try:
        results = local.self_serve_search(name, city, client_ip(request))
    except local.LookupLimited as e:
        return page("self_serve.html", 429, f=f, results=None, error=str(e))
    except Exception:  # noqa: BLE001  (Places outage or monthly free cap reached)
        return page("self_serve.html", 503, f=f, results=None, error="Google search isn't answering right now. Try again in a minute.")
    if not results:
        return page("self_serve.html", f=f, results=[], error=None)
    return page("self_serve.html", f=f, results=results, error=None)


@app.post("/website-preview/pick")
def self_serve_pick(request: Request, place_id: str = Form(...)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", place_id):
        raise HTTPException(400)
    try:
        tok = local.self_serve_build(place_id, client_ip(request))
    except local.LookupLimited as e:
        return page("self_serve.html", 429, f={"name": "", "city": ""}, results=None, error=str(e))
    return RedirectResponse(f"/b/{tok}", status_code=303)


def note_visit(b, name: str | None = None) -> None:
    """Their visit counts; the first one = hot lead: tell Nikko right away (email + phone push)."""
    if not local.record_visit(b):
        return
    if not name:  # they're looking at the copy of their site on Cloudflare: the name-level call is enough
        name = (local.lite_details(b) or {}).get("name") or "A business"
    self_serve = (b["source"] or "") == "self_serve"
    what = "built their own free preview" if self_serve else "opened their preview"
    staff_link = config.link(f"/b/{b['token']}?staff=1")
    emailer.alert(f"{name} {what}", f"{name} ({b['category']}, {b['city']}) {what}.\n"
                  f"Emails sent so far: {b['emails_sent']}. Preview: {staff_link}\n"
                  f"Admin: {config.admin_link('/admin/local#activity')}",
                  push=f"{name} ({b['city']}) {what}", click=staff_link, priority="high",
                  tags="wave" if self_serve else "eyes",
                  actions=[("See their preview", staff_link),
                           ("Sign-ups and sales", config.admin_link("/admin/local#activity"))])


@app.get("/b/{token}", response_class=HTMLResponse)
def business_preview(token: str, staff: str = "", sent: str = ""):
    b, d, err = _live_business(token)
    if err:
        return err
    local.fill_band(b, d)  # emails written without Google's full details couldn't record it (2026-12-15)
    if staff != "1":  # our own reviews (admin links) don't count as the business visiting, which stops its emails
        note_visit(b, d["name"])
    ctx = local.preview_context(b, d)
    offer = local.email_offer(b)  # the holiday price for businesses we emailed (Nikko 2026-12-11)
    full_price = local.website_price(b)  # what its first email quoted (January price test), else the list price
    price = full_price - (offer["cents"] if offer else 0)
    offer_until = local.offer_day(offer["ends"]) if offer and offer["ends"] else None
    offer_short = local.abbr_day(offer["ends"]) if offer and offer["ends"] else None
    pro_price = PRICES["website_pro"] if config.WEBSITE_PRO_ENABLED else None
    # the Q&A that answers the owner on the spot: price, what's included, changes, web address (2026-12-09)
    assist = (assistant.sales_knowledge(b, name=d["name"], price=price, full_price=full_price,
                                        offer_until=offer_until, pro_price=pro_price, expires=local._take_down(b),
                                        redesign=bool(ctx.get("site")), staff=staff == "1",
                                        pictures=local.preview_pictures(b, d),
                                        holiday=local._short_day(offer["ends"]) if offer and offer["holiday"] else None)
              if config.ASSISTANT_ENABLED and config.LOCAL_GATE != "consult" else None)
    return _noindex(page("biz_preview.html", **ctx, gate=config.LOCAL_GATE, staff=staff == "1",
                         price=price, full_price=full_price, offer=offer, offer_until=offer_until,
                         offer_short=offer_short, pro_price=pro_price, assist=assist,
                         domain_price=config.PRICE_DOMAIN_SETUP if config.DOMAIN_SETUP_ENABLED
                         and not config.DOMAIN_INCLUDED else None,
                         bullets=preview_bullets(d, ctx), whats_new=whats_new(ctx), listing_tips=listing_tips(ctx),
                         change_hint=local.change_hint(d, b), take_down_day=local._take_down(b) if b["expires_at"] else "",
                         change_sent=sent == "1"))


_NEW_LINES = {"mobile": "Built for phones first", "call": "Calls in one tap",
              "reviews": "Your Google rating up front", "https": "Secure (https), no \"Not secure\" warning",
              "cta": "A clear button to call or get directions", "fresh": "Up to date, with this year's details",
              "headline": "Says what you do and where, in one line", "modern": "Built with modern code"}


def preview_bullets(d: dict, ctx: dict) -> list[str]:
    """What the side panel promises: only what this site really has."""
    out = []
    if d.get("phone"):
        out.append("One-tap Call and Directions on every screen")
    rated = d.get("rating") and (d.get("reviews") or 0) >= 5  # shown from 5 reviews on (copywriter.build)
    if d.get("hours") and rated:
        out.append("Your opening hours and your Google rating on the page")
    elif d.get("hours"):
        out.append("Your opening hours on the page")
    elif rated:
        out.append("Your Google rating on the page")
    out.append("Automatic accessibility check included (based on the WCAG 2.2 AA guidelines)")
    if config.DOMAIN_INCLUDED:
        out.append("On your own web address: a new .com we set up for you, or the one you have")
    if config.FREE_EDITS:
        out.append("One free round of changes after it's live")
    return out


def whats_new(ctx: dict) -> list[str]:
    """Up to three neutral lines on what the new site does that theirs doesn't (no score, no "errors")."""
    d = ctx.get("d") or {}
    keys = [c["key"] for c in ctx.get("site_fails") or []
            if c["key"] != "reviews" or (d.get("rating") and (d.get("reviews") or 0) >= 5)]  # shown from 5 reviews on
    keys = [k for k in keys if k != "call" or d.get("phone")]
    return [_NEW_LINES[k] for k in keys if k in _NEW_LINES][:3]


def listing_tips(ctx: dict) -> list[str]:
    """Plain, free tips for their Google listing (folded at the bottom of the page; no score, nothing about ratings)."""
    if (ctx.get("d") or {}).get("name_only"):  # we didn't see their listing: nothing to say about it
        return []
    keep = ("Opening hours", "Photos", "Reviews", "Phone number")
    return [i["fix"] for i in ctx.get("insights") or [] if not i["passed"] and i.get("fix") and i["label"] in keep][:3]


@app.post("/b/{token}/change")
def business_change(token: str, request: Request, message: str = Form(""), email: str = Form(""),
                    website: str = Form(""), staff: str = Form("")):
    """"Want a change first? It's free." from the preview page: saved for Nikko (admin list + phone push)."""
    b = local.get(token)
    wants_json = "application/json" in (request.headers.get("accept") or "")
    if not b or local.is_expired(b):
        raise HTTPException(404)
    text = (message or "").strip()
    if website or len(text) < 3:  # the hidden field is filled by bots only
        return JSONResponse({"ok": True}) if wants_json else RedirectResponse(f"/b/{token}#change", 303)
    if email.strip() and not outreach.EMAIL_RE.match(email.strip()):
        return JSONResponse({"ok": False, "error": "email"}, status_code=400)
    recent = db.q1("SELECT COUNT(*) n FROM change_requests WHERE business_id=? AND created_at>=?",
                   (b["id"], db.iso(db.now() - timedelta(days=1))))["n"]
    if staff != "1" and recent < 5:  # 5 a day per preview is plenty; more is someone hammering the form
        local.add_change_request(b, "page", text[:1500], from_email=email.strip() or b["contact_email"])
    if wants_json:
        return JSONResponse({"ok": True})
    return RedirectResponse(f"/b/{token}?sent=1{'&staff=1' if staff == '1' else ''}#change", status_code=303)


@app.post("/b/{token}/price-seen")
def business_price_seen(token: str):
    """Their preview page says the price was on their screen: tells a click that never got that far from a "no"."""
    db.ex("UPDATE businesses SET price_seen_at=COALESCE(price_seen_at, ?) WHERE token=? AND first_visit_at IS NOT NULL",
          (db.iso(), token))
    return JSONResponse({"ok": True})


@app.get("/b/{token}/consult")
def business_consult(token: str):
    b = local.get(token)
    if not b:
        raise HTTPException(404)
    db.ex("UPDATE businesses SET consult_clicked_at=COALESCE(consult_clicked_at, ?), updated_at=?, "
          "stage=CASE WHEN stage NOT IN ('paid','optout') THEN 'consult' ELSE stage END WHERE id=?",
          (db.iso(), db.iso(), b["id"]))
    if not b["consult_clicked_at"]:  # first click only: a warm lead asking to talk
        staff_link = config.link(f"/b/{token}?staff=1")
        emailer.alert(f"Consult clicked: {b['category']} in {b['city']}",
                      f"They clicked \"book a consult\" on their preview. Look in {config.SUPPORT_EMAIL} for their "
                      f"message. Preview: {staff_link}",
                      push=f"Consult clicked: {b['category']} in {b['city']}", click=staff_link, priority="high",
                      tags="speech_balloon", actions=[("See their preview", staff_link)])
    return RedirectResponse(config.CONSULT_URL or f"mailto:{config.SUPPORT_EMAIL}", status_code=302)


@app.get("/m/{token}", response_class=HTMLResponse)
def mock_site(token: str, staff: str = "", embed: str = "", look: str = ""):
    b, d, err = _live_business(token, view=True)  # someone is looking: their Google photos + reviews, fetched now
    if err:
        return err
    # &look=3d (staff only): this business in the 3D design, whatever the test says (/admin/local has examples)
    scene = scenes.trade(b["category"], d.get("type_label", ""), d.get("type", "")) if staff == "1" and look == "3d" else None
    c = local.site_content(b, d, view=True, scene=scene)
    # the website assistant, working on their preview (staff views never tell us someone tried it)
    assist = (assistant.knowledge(c, mode="staff" if staff == "1" else "preview", post=f"/m/{token}/assistant")
              if config.ASSISTANT_ENABLED else None)
    # embed=1: shown in the phone on their preview page, so no "Make it yours" link back to that same page
    # (2026-12-16) nor the chat's pop-up line, which covered their name and headline in that small phone, nor the
    # "concept" line, which the page around it says already
    if assist and embed == "1":
        assist = dict(assist, tease="")
    html = env.get_template(scenes.template(c)).render(c=c, mock=True, embed=embed == "1", assist=assist,
                                                 preview_link=None if embed == "1" else f"/b/{token}#offer")
    return _noindex(HTMLResponse(html))


_STOCK_FILE = re.compile(r"[a-z]+-\d\.jpg")


@app.get("/m/_stock/{fname}")
def stock_photo(fname: str):
    """Our stock photos for previews (Pexels License, hosted with the site)."""
    f = local.STOCK_DIR / fname
    if not _STOCK_FILE.fullmatch(fname) or not f.is_file():
        raise HTTPException(404)
    return Response(f.read_bytes(), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=2592000"})


@app.get("/m/_scene/{which}/{fname}")
def scene_picture(which: str, fname: str):
    """The 3D designs' own pictures (scenes.py)."""
    f = scenes.files().get(f"{scenes.HOSTED}/{which}/{fname}")
    if not f:
        raise HTTPException(404)
    return Response(f.read_bytes(), media_type="image/webp", headers={"Cache-Control": "public, max-age=2592000"})


@app.get("/m/{token}/photo")
def preview_photo(token: str, n: str = "", s: str = ""):
    """One of the business's own Google photos, fetched from Google now, for the page being viewed. Nothing is stored
    or cached: we ask Google for a short-lived link and send the browser there. When today's photo budget is used
    up or Google doesn't answer there is no picture, and the page takes the frame and the photographer's name away
    (never our stock photo: it would stand under that name)."""
    from . import places
    b = local.get(token)
    if not b or not local.photo_sig_ok(token, n, s):
        raise HTTPException(404)
    no_store = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    pc = places.client()
    try:
        if not pc or local.is_expired(b):
            raise places.PlacesError("unavailable")
        return RedirectResponse(pc.photo_uri(n), status_code=302, headers=no_store)
    except places.PlacesError:
        raise HTTPException(404, headers=no_store)


@app.post("/b/{token}/ask")
def business_ask(token: str, email: str = Form(""), message: str = Form(""), website: str = Form("")):
    """A question for a person from the Q&A on the offer page: emailed to Nikko (Reply-To = the asker) + a push."""
    body, status = assistant.take_question(local.get(token), email, message, website)
    return JSONResponse(body, status_code=status)


@app.post("/m/{token}/assistant")
def mock_assistant(token: str, kind: str = Form("q")):
    """Someone used the chat button on a preview: noted (and pushed to Nikko) the first time. Nothing typed."""
    b = local.get(token)
    if not b:
        raise HTTPException(404)
    return {"ok": True, "first": assistant.record_try(b, "lead" if kind == "lead" else "q")}


@app.get("/optout/{token}", response_class=HTMLResponse)
def optout_form(token: str):
    if not local.get(token):
        return msg("Not found", f"That link isn't valid. Email {config.SUPPORT_EMAIL} and we'll remove you.", 404)
    return _noindex(page("optout.html", done=False))


@app.post("/optout/{token}", response_class=HTMLResponse)
def optout_submit(token: str):
    b = local.get(token)
    if b and b["stage"] != "optout":
        local.optout(b)
    return page("optout.html", done=True)


# ------------------------------------------------------------------ purchase -> setup -> live
@app.get("/site-setup/{tok}", response_class=HTMLResponse)
def site_setup_form(tok: str):
    order = db.q1(_WEB_ORDER, (tok,))
    if not order:
        return msg("Link not found", "This setup link isn't valid.", 404)
    site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],))
    if site and site["status"] == "live":
        return RedirectResponse(f"/s/{site['slug']}", status_code=303)
    pro = order["tier"] == "website_pro"
    buy_domain = order["addon"] == "domain"
    choose = config.DOMAIN_INCLUDED and not buy_domain  # 2026-12-08: new .com (we buy it) or their own, both included
    f = {"owner_email": order["email"], "dkind": "new"}
    b = db.q1("SELECT * FROM businesses WHERE id=?", (order["business_id"],)) if order["business_id"] else None
    d = local.live_details(b) if b else None
    if d:  # prefill from Google + their current site once; from then on the owner's own answers are what we store
        c = local.site_content(b, d)
        f.update({"name": c["name"], "phone": c["phone"] or "", "address": c["address"] or "", "city": c["city"] or "",
                  "maps_uri": c["maps_uri"] or "", "tagline": c["headline"], "blurb": c["sub"],
                  "services": "\n".join(s["name"] for s in c["services"]), "hours": "\n".join(c["hours"] or [])})
        if c["email"]:
            f["email"] = c["email"]
        own = (((json.loads(b["site_json"]) if b["site_json"] else None) or {}).get("domain") or "").removeprefix("www.")
        if choose and own:  # they already have a website: keep their address
            f.update({"dkind": "own", "domain": own})
        elif buy_domain or choose:
            f["domain"] = domains.suggest(c["name"])
    return page("site_setup.html", f=f, error=None, pro=pro, buy_domain=buy_domain, choose=choose, edit=False,
                pdf=f"/bp/{tok}.pdf" if b else None, stays=google_stays(b, d))


@app.post("/site-setup/{tok}", response_class=HTMLResponse)
def site_setup_submit(tok: str, name: str = Form(...), tagline: str = Form(...), blurb: str = Form(...),
                      services: str = Form(...), phone: str = Form(""), email: str = Form(""), address: str = Form(""),
                      city: str = Form(""), maps_uri: str = Form(""), hours: str = Form(""), owner_email: str = Form(...),
                      domain: str = Form(""), notes: str = Form(""), dkind: str = Form(""), license_no: str = Form("")):
    order = db.q1(_WEB_ORDER, (tok,))
    if not order:
        return msg("Link not found", "This setup link isn't valid.", 404)
    site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],))
    if site["status"] == "live":
        return RedirectResponse(f"/s/{site['slug']}", status_code=303)
    pro = order["tier"] == "website_pro"
    paid_addon = order["addon"] == "domain"  # bought the old +$49 add-on at checkout
    choose = config.DOMAIN_INCLUDED and not paid_addon
    dkind = "own" if dkind == "own" else "new"
    buy_domain = paid_addon or (choose and dkind == "new")  # a new .com we buy for them
    form = {"name": name, "tagline": tagline, "blurb": blurb, "services": services, "phone": phone, "email": email,
            "address": address, "city": city, "maps_uri": maps_uri, "hours": hours, "owner_email": owner_email,
            "domain": domain, "notes": notes, "dkind": dkind, "license_no": license_no}

    def again(error: str):
        return page("site_setup.html", 400, f=form, error=error, pro=pro, buy_domain=paid_addon, choose=choose,
                    edit=False, pdf=None)
    if not outreach.EMAIL_RE.match(owner_email.strip()):
        return again("Enter a valid email for your confirmation.")
    if email.strip() and not outreach.EMAIL_RE.match(email.strip()):
        return again("The contact email doesn't look right.")
    domain = domains.clean(domain)
    if domain and not domains.valid(domain):
        return again("The domain should look like yourbusiness.com")
    if buy_domain and not domain:
        return again("Pick the web address you'd like, e.g. yourbusiness.com")
    dom_status = None
    if buy_domain:  # their new .com (in the price): bought by hand unless DOMAIN_AUTO_BUY is on
        try:
            dom_status = _new_domain_status(domain)
        except domains.DomainError as e:
            return again(f"We can't get {domain}: {e}. Try another address.")
        if not paid_addon:  # marks the order as a new .com we owe them (Sales: Approve / Deny)
            db.update("orders", order["id"], {"addon": "domain"})
    if maps_uri and not maps_uri.startswith("https://"):
        maps_uri = ""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "site"
    slug, n = base, 1
    while db.q1("SELECT 1 FROM sites WHERE slug=?", (slug,)):
        n += 1
        slug = f"{base}-{n}"
    b = db.q1("SELECT * FROM businesses WHERE id=?", (order["business_id"],)) if order["business_id"] else None
    d = local.live_details(b) if b else None
    changed = json.loads(b["preview_json"] or "{}") if b else {}
    content = {"name": name.strip(), "tagline": tagline.strip(), "blurb": blurb.strip(),
               "services": [s.strip() for s in services.splitlines() if s.strip()][:12], "phone": phone.strip(),
               "email": email.strip() or None, "address": address.strip(), "city": city.strip(),
               "maps_uri": maps_uri.strip(), "hours": [h.strip() for h in hours.splitlines() if h.strip()],
               "license_no": license_no.strip()[:60], "type": (d or {}).get("type", ""), "requested_domain": domain or None,
               # snapshot for the premium template: their current site (logo, photos, colours, socials, about text)
               # and the Google rating at publish time
               "theme": local.theme_for((d or {}).get("type", ""), b["category"] if b else "", (d or {}).get("type_label", ""))["key"],
               "site": json.loads(b["site_json"]) if b and b["site_json"] else None,
               "rating": (d or {}).get("rating"), "reviews": (d or {}).get("reviews") or 0,
               # changes they asked for on their preview that the form doesn't show
               "about": changed.get("about"), "color": changed.get("color"),
               "type_label": (d or {}).get("type_label", ""), "category": b["category"] if b else "", "state": ((d or {}).get("postal") or {}).get("state", ""),
               "scene": scenes.scene_of(b, d or {}) if b else None}  # the 3D design they saw stays
    if domain and not buy_domain and not pro and domains.enabled():  # their own domain: add it to our host now
        try:
            dom_status = domains.connect(domain)
        except Exception:  # noqa: BLE001
            dom_status = "manual"
    elif domain and not buy_domain and not pro:
        dom_status = "manual"
    db.update("sites", site["id"], {"slug": slug, "content_json": json.dumps(content), "status": "live",
                                    "category": content["type"], "live_at": db.iso(), "first_live_at": db.iso(),
                                    "domain": domain if dom_status else None, "domain_status": dom_status})
    db.update("orders", order["id"], {"token_used": 1, "email": owner_email.strip()})
    sitepub.publish_safely()
    from . import emailer
    link = config.link(f"/s/{slug}")
    pdf = config.link(f"/bp/{tok}.pdf") if b else None
    page2 = "The PDF also has a second page: your business details written out, ready to copy into Google, Bing and ChatGPT."
    pdf_html = f'<p><b>Your 1-page plan for getting seen online (PDF):</b> <a href="{pdf}">{pdf}</a><br>{page2}</p>' if pdf else ""
    pdf_text = f"\nYour 1-page plan for getting seen online (PDF): {pdf}\n{page2}" if pdf else ""
    end = db.now() + timedelta(days=config.WEBSITE_TERM_DAYS)  # Nikko 2026-12-14: the price is a year online
    term_text = (f"It stays online for a full year, until {end:%B} {end.day}, {end.year}. Before then I'll email you "
                 "about the next year; nothing is charged without your OK.")
    if pro:
        dom_text = (f"We're now polishing the words and photos{', connecting ' + domain if domain else ''} and tidying your "
                    f"Google profile. You'll hear from us within {config.WEBSITE_PRO_DAYS} business days, with the steps "
                    "only you can do, like adding us as a manager on your Google profile.")
        dom_html = f"<p>{dom_text}</p>"
    elif buy_domain:
        dom_text = (f"Your new web address {domain} is being set up for you, and we'll email you when it's live. Nothing "
                    "for you to do. It's yours to keep, and after 60 days you can move it to another company.")
        dom_html = f"<p><b>Your domain:</b> {dom_text}</p>"
    elif domain:
        dom_text = (f"To show the site on {domain}: at the company where you bought {domain}, add a CNAME record for "
                    f"www pointing to {config.CUSTOM_DOMAIN_TARGET}, and forward {domain} to www.{domain}. "
                    "We do the rest, including the secure padlock. Not sure how? Reply with the company's name and "
                    "we'll send the exact steps for it.")
        dom_html = f"<p><b>Your domain:</b> {dom_text}</p>"
    else:
        dom_text = (f"Want your own domain? At your domain registrar add a CNAME record for www pointing to "
                    f"{config.CUSTOM_DOMAIN_TARGET}, then reply with the domain and we'll connect it.")
        dom_html = f"<p><b>Want your own domain?</b> {dom_text}</p>"
    edit_link = config.link(f"/site-edit/{tok}")
    edit_html = (f'<p><b>Your free round of changes:</b> <a href="{edit_link}">{edit_link}</a> '
                 "(change the text, services or hours yourself, and the site updates).</p>" if config.FREE_EDITS else "")
    edit_text = f"\nYour free round of changes: {edit_link}" if config.FREE_EDITS else ""
    try:
        emailer.send(
            "delivery", owner_email.strip(), f"Your website is live: {name}",
            f'<p>Your website is live: <a href="{link}">{link}</a></p><p>{term_text}</p>{pdf_html}'
            f"<p><b>Add it to Google:</b> put this link as the website on your Google Business Profile so customers find it.</p>"
            f"{dom_html}{edit_html}",
            f"Your website is live: {link}\n{term_text}{pdf_text}\n\nAdd it as the website on your Google Business Profile.\n{dom_text}"
            f"{edit_text}",
            order_id=order["id"])
    except Exception:  # noqa: BLE001
        pass
    todo = {"manual": ("BUY IT BY HAND in Cloudflare and connect it, then tap Approve in Sales" if buy_domain else
                       "CONNECT IT BY HAND (Pages > reelkix > Custom domains), then tap Approve in Sales"),
            "registering": "registration running, connects itself", "connected": "done, connected",
            "waiting_dns": "added to our host, waits for their CNAME"}.get(dom_status or "", "-")
    sales = config.admin_link("/admin/local#sales")
    needs_you = dom_status == "manual" or pro
    emailer.alert(f"Website setup received ({'done-for-you' if pro else 'DIY'}): {name.strip()}",
                  f"Site: {link}\nOwner: {owner_email.strip()}\nDomain: {domain or '-'} "
                  f"({('new .com add-on' if paid_addon else 'new .com, in the price') if buy_domain else 'their own'}): {todo}\n"
                  f"Notes: {notes.strip()[:2000] or '-'}\n"
                  + ("Send them the steps to add us as a manager on their Google profile"
                     f"{' and to point ' + domain + ' here' if domain and not buy_domain else ''}.\n" if pro else "")
                  + f"Sales (approve / deny the domain): {sales}",
                  push=f"Site live: {name.strip()}" + (f" - buy {domain} (new .com)" if buy_domain and dom_status == "manual"
                                                       else " - domain needs you" if dom_status == "manual"
                                                       else " - done-for-you: you build it" if pro else ""),
                  click=sales, priority="high" if needs_you else "default", tags="rocket",
                  actions=[("Open sales", sales), ("See the site", link)])
    return RedirectResponse(f"/s/{slug}", status_code=303)


def _new_domain_status(domain: str) -> str:
    """A new .com the buyer paid for. Nikko 2026-12-08: bought by hand ("manual": push + Sales -> Approve) until
    DOMAIN_AUTO_BUY is switched on; then Cloudflare buys and connects it. Raises DomainError when it can't be had."""
    if not (config.DOMAIN_AUTO_BUY and domains.enabled()):
        return "manual"
    try:
        return domains.buy(domain)
    except domains.DomainError:
        raise
    except Exception:  # noqa: BLE001  (Cloudflare down: the site goes live now, the domain is finished by hand)
        return "manual"


def _domain_target(tok: str):
    """A paid new-.com order whose first address we couldn't get: the owner picks another at /site-domain/<tok>."""
    order = db.q1(_WEB_ORDER, (tok,))
    site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],)) if order else None
    if not site or order["addon"] != "domain" or site["domain_status"] != "denied":
        return None, None, msg("Link not found", f"This link isn't valid any more. Questions? {config.SUPPORT_EMAIL}", 404)
    return order, site, None


def _domain_page(error: str | None, value: str = "", status: int = 200):
    form = (f'<form method="post"><label for="domain">Your new web address</label>'
            f'<input id="domain" name="domain" required placeholder="yourbusiness.com" value="{escape(value)}">'
            f'<p style="margin-top:16px"><button class="btn">Use this address</button></p></form>')
    err = f'<p style="color:#b91c1c"><b>{escape(error)}</b></p>' if error else ""
    return _noindex(msg("Pick another web address",
                        f"{err}<p>The address you picked first wasn't available. Pick another one: it's already paid for, "
                        "and we buy it and connect it to your site for you.</p>" + form, status))


@app.get("/site-domain/{tok}", response_class=HTMLResponse)
def site_domain_form(tok: str):
    order, site, err = _domain_target(tok)
    if err:
        return err
    return _domain_page(None, domains.suggest(json.loads(site["content_json"] or "{}").get("name") or ""))


@app.post("/site-domain/{tok}", response_class=HTMLResponse)
def site_domain_submit(tok: str, domain: str = Form(...)):
    order, site, err = _domain_target(tok)
    if err:
        return err
    dom = domains.clean(domain)
    if not domains.valid(dom):
        return _domain_page("The address should look like yourbusiness.com", domain, 400)
    try:
        status = _new_domain_status(dom)
    except domains.DomainError as e:
        return _domain_page(f"We can't get {dom}: {e}. Try another address.", domain, 400)
    db.update("sites", site["id"], {"domain": dom, "domain_status": status})
    name = json.loads(site["content_json"] or "{}").get("name") or "their site"
    sales = config.admin_link("/admin/local#sales")
    emailer.alert(f"New web address picked: {dom}", f"{name} picked {dom} after the first one wasn't available.\n"
                  f"Buy it and connect it, open {config.SITE_URL}/chatgpt-website-check/ to see that search robots are let in, then tap Approve in Sales: {sales}",
                  push=f"{name} picked {dom}: buy it and connect it", click=sales, priority="high", tags="globe_with_meridians",
                  actions=[("Open sales", sales)])
    return _noindex(msg("Thanks!", f"We're setting up <b>{escape(dom)}</b> for your site now, and we'll email you when "
                                   "it's live. Nothing else for you to do."))


@app.get("/bp/{tok}.pdf")
def business_pdf(tok: str):
    """1-page getting-seen plan for a paid website order (re-fetches Google details; nothing from Google is stored),
    and a second page with the details they confirmed, to copy into their listings."""
    order = db.q1(_WEB_ORDER, (tok,))
    if not order or order["status"] == "refunded" or not order["business_id"]:
        raise HTTPException(404)
    b = db.q1("SELECT * FROM businesses WHERE id=?", (order["business_id"],))
    try:
        d = local.live_details(b) if b else None
    except Exception:  # noqa: BLE001
        d = None
    if not d:
        return msg("Not available right now", "We couldn't load your Google details. Try again in a few minutes.", 503)
    ctx = local.preview_context(b, d)
    site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],))
    url = config.link(f"/s/{site['slug']}") if site and site["status"] == "live" else None
    from . import bizpdf
    theme = local.theme_for(d.get("type", ""), b["category"] or "", d.get("type_label") or "")["key"]
    own = sitepub._clean_domain(site["domain"]) if url and site["domain_status"] == "connected" else ""
    kit = bizpdf.listing_kit(json.loads(site["content_json"]), url, own) if url else None
    url = f"https://www.{own}" if own else url  # both pages name the same address
    data = bizpdf.render(d["name"], d.get("address") or "", local.seen_plan(theme, ctx["insights"], b, d, ctx.get("site")), url,
                         order["tier"] == "website_pro", (d.get("type_label") or b["category"] or "").lower(), kit)
    fname = re.sub(r"[^A-Za-z0-9]+", "-", d["name"]).strip("-")[:40] or "check-up"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}-getting-seen-plan.pdf"',
                             "X-Robots-Tag": "noindex, nofollow"})


@app.get("/s/{slug}", response_class=HTMLResponse)
def live_site(slug: str):
    site = db.q1("SELECT * FROM sites WHERE slug=? AND status='live'", (slug,))
    if not site:
        return msg("Not found", "No site here.", 404)
    return HTMLResponse(sitepub.site_html(site))


@app.post("/s/{slug}/lead")
def site_lead(slug: str, request: Request, name: str = Form(""), contact: str = Form(""), message: str = Form(""),
              website: str = Form("")):
    """A message from the website assistant on a paid site (also from the customer's own domain, hence CORS)."""
    site = db.q1("SELECT * FROM sites WHERE slug=?", (slug,))
    res, status = assistant.take_lead(site, name, contact, message, website, client_ip(request))
    return JSONResponse(res, status_code=status, headers={"Access-Control-Allow-Origin": "*"})


@app.get("/s/{slug}/lead/{tok}", response_class=HTMLResponse)
def site_lead_view(slug: str, tok: str):
    lead = db.q1("SELECT l.* FROM site_leads l JOIN sites s ON s.id=l.site_id WHERE l.token=? AND s.slug=?", (tok, slug))
    if not lead:
        return _noindex(msg("Not found", "This message is no longer here (messages are kept for "
                                         f"{config.ASSISTANT_KEEP_DAYS} days).", 404))
    who = f"<p><b>{escape(lead['name'])}</b> · {escape(lead['contact'])}<br>{escape(lead['message'] or '')}</p>"
    if lead["status"] == "handled":
        return _noindex(msg("Handled", who + "<p>Marked as handled. No reminder will be sent.</p>"))
    return _noindex(msg("Website message", who + f'<form method="post"><button class="btn">Mark as handled</button></form>'))


@app.post("/s/{slug}/lead/{tok}", response_class=HTMLResponse)
def site_lead_done(slug: str, tok: str):
    lead = db.q1("SELECT l.id FROM site_leads l JOIN sites s ON s.id=l.site_id WHERE l.token=? AND s.slug=?", (tok, slug))
    if not lead:
        raise HTTPException(404)
    assistant.mark_handled(tok)
    return _noindex(msg("Handled", "Marked as handled. No reminder will be sent. Thanks!"))


@app.get("/site-host/{host}", response_class=HTMLResponse)
def live_site_for_host(host: str):
    """A customer's own domain: reelkix.com's Cloudflare middleware forwards their host here."""
    dom = domains.clean(host)
    site = db.q1("SELECT * FROM sites WHERE status='live' AND domain=?", (dom,)) if domains.valid(dom) else None
    if not site:
        return msg("Not found", "No site here yet.", 404)
    return HTMLResponse(sitepub.site_html(site))


def _edit_target(tok: str):
    order = db.q1(_WEB_ORDER, (tok,))
    site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],)) if order else None
    if not site or site["status"] != "live":
        return None, msg("Link not found", "This link isn't valid.", 404)
    if (site["edits_used"] or 0) >= config.FREE_EDITS:
        return None, msg("Your free changes are used",
                         f"You've used your free round of changes. For more, reply to your website email "
                         f"({config.SUPPORT_EMAIL}) with what you'd like changed.", 403)
    return site, None


@app.get("/site-edit/{tok}", response_class=HTMLResponse)
def site_edit_form(tok: str):
    site, err = _edit_target(tok)
    if err:
        return err
    c = json.loads(site["content_json"])
    f = {**c, "services": "\n".join(c.get("services") or []), "hours": "\n".join(c.get("hours") or [])}
    return _noindex(page("site_setup.html", f=f, error=None, pro=False, buy_domain=False, edit=True, pdf=None))


@app.post("/site-edit/{tok}", response_class=HTMLResponse)
def site_edit_submit(tok: str, name: str = Form(...), tagline: str = Form(...), blurb: str = Form(...),
                     services: str = Form(...), phone: str = Form(""), email: str = Form(""), address: str = Form(""),
                     city: str = Form(""), maps_uri: str = Form(""), hours: str = Form(""), license_no: str = Form("")):
    site, err = _edit_target(tok)
    if err:
        return err
    c = json.loads(site["content_json"])
    form = {**c, "name": name, "tagline": tagline, "blurb": blurb, "services": services, "phone": phone,
            "email": email, "address": address, "city": city, "maps_uri": maps_uri, "hours": hours, "license_no": license_no}
    if email.strip() and not outreach.EMAIL_RE.match(email.strip()):
        return page("site_setup.html", 400, f=form, error="The contact email doesn't look right.", pro=False,
                    buy_domain=False, edit=True, pdf=None)
    c.update({"name": name.strip(), "tagline": tagline.strip(), "blurb": blurb.strip(),
              "services": [x.strip() for x in services.splitlines() if x.strip()][:12], "phone": phone.strip(),
              "email": email.strip() or None, "address": address.strip(), "city": city.strip(),
              "maps_uri": maps_uri.strip() if maps_uri.startswith("https://") else "",
              "hours": [x.strip() for x in hours.splitlines() if x.strip()], "license_no": license_no.strip()[:60]})
    db.ex("UPDATE sites SET content_json=?, live_at=?, edits_used=COALESCE(edits_used,0)+1 WHERE id=?",
          (json.dumps(c), db.iso(), site["id"]))
    sitepub.publish_safely()
    emailer.alert(f"Free edit used: {name.strip()}", f"Site: {config.link('/s/' + site['slug'])}\n"
                  "The owner changed their own site (their one free round). Nothing to do.")
    return RedirectResponse(f"/s/{site['slug']}?fresh=1", status_code=303)  # skips reelkix.com's cached copy


# ------------------------------------------------------------------ admin
STAGES = {"new": "('built','contact_found','approved')", "contacted": "('contacted')",
          "visited": "('visited','consult')", "paid": "('paid')", "closed": "('skipped','optout','expired')"}


def needs_you() -> dict:
    """Only what waits on a person. Everything else on the Local page runs by itself."""
    held_q = ("FROM businesses WHERE hold_reason IS NOT NULL AND contact_email IS NOT NULL AND emails_sent=0 "
              "AND stage IN ('built','contact_found','approved')")
    held = db.q(f"SELECT * {held_q} ORDER BY updated_at DESC LIMIT 10")
    consult_cut = db.iso(db.now() - timedelta(days=30))
    return {
        # admin lists use the name-level Google call (Pro SKU); full calls are kept for preview visits
        "held": [{"b": b, "d": local.lite_details(b)} for b in held],
        "held_n": db.q1(f"SELECT COUNT(*) n {held_q}")["n"],
        "consults": [{"b": b, "d": local.lite_details(b)} for b in db.q(
            "SELECT * FROM businesses WHERE stage='consult' AND consult_clicked_at>=? ORDER BY consult_clicked_at DESC LIMIT 10",
            (consult_cut,))],
        "setup": db.q("SELECT * FROM sites WHERE status='setup' ORDER BY id DESC LIMIT 20"),
        "clips_review": db.q1("SELECT COUNT(*) n FROM clip_leads WHERE stage='samples_ready'")["n"],
        "changes": db.q1("SELECT COUNT(DISTINCT business_id) n FROM change_requests WHERE status='new'")["n"],
        "auto": config.LOCAL_AUTO_SEND,
        "sent_today": outreach._sent_today(),
        "cap": config.OUTREACH_DAILY_SEND_LIMIT,
    }


def _domain_todo(r: dict, want: str | None) -> str | None:
    """Where a sale's web address stands: None (none asked for), form (they haven't sent the setup form yet),
    connected, denied (owner is picking another), needs_you (buy and/or connect it, then Approve)."""
    if not want and r["addon"] == "domain":
        return "form" if r["site_status"] != "live" else "denied" if r["domain_status"] == "denied" else None
    if not want:
        return None
    if r["site_status"] != "live":
        return "form"
    if r["domain_status"] in ("connected", "denied"):
        return r["domain_status"]
    return "needs_you"


def sales(limit: int = 30) -> list[dict]:
    """Everything bought, newest first, with what (if anything) still waits on Nikko."""
    rows = db.q("SELECT o.id, o.tier, o.price_cents, o.addon, o.email, o.status, o.created_at, o.business_id, "
                "s.id AS site_id, s.slug, s.status AS site_status, s.plan, s.domain, s.domain_status, s.content_json, "
                "s.edits_used, b.category, b.city, b.token AS btoken FROM orders o "
                "LEFT JOIN sites s ON s.order_id=o.id LEFT JOIN businesses b ON b.id=o.business_id "
                "ORDER BY o.id DESC LIMIT ?", (limit,))
    out = []
    for row in rows:
        r = dict(row)
        c = json.loads(r["content_json"]) if r["content_json"] else {}
        name = c.get("name")
        if not name and r["business_id"] and r["site_status"] != "live":
            b = db.q1("SELECT * FROM businesses WHERE id=?", (r["business_id"],))
            name = (local.lite_details(b) or {}).get("name") if b else None
        want = r["domain"] or c.get("requested_domain")
        what = {"website": "Website", "website_pro": "Done-for-you website"}.get(r["tier"], f"Audit ({r['tier']})")
        out.append({**r, "name": name or (f"{r['category']} in {r['city']}" if r["category"] else "Order " + str(r["id"])),
                    "what": what + (" + new .com" if r["addon"] == "domain" else ""), "want_domain": want,
                    "domain_todo": _domain_todo(r, want)})
    return out


def signups(days: int = 14, limit: int = 15) -> list[dict]:
    """Businesses that built their own free preview or opened ours, newest first."""
    since = db.iso(db.now() - timedelta(days=days))
    rows = db.q("SELECT * FROM businesses WHERE first_visit_at>=? ORDER BY first_visit_at DESC LIMIT ?", (since, limit))
    return [{"b": b, "d": local.lite_details(b)} for b in rows]


@app.get("/admin/local/changes", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_changes(done: str = ""):
    """Change requests from previews (the box on the page, or a reply to our email): make the change here, then
    send the "your change is in" note (prefilled, edit it first)."""
    rows = db.q("SELECT business_id, MAX(created_at) last FROM change_requests WHERE status=? GROUP BY business_id "
                "ORDER BY last DESC LIMIT 30", ("done" if done else "new",))
    items = []
    for r in rows:
        b = db.q1("SELECT * FROM businesses WHERE id=?", (r["business_id"],))
        if not b:
            continue
        d = local.live_details(b) or local.lite_details(b) or {"name": b["place_id"]}
        reqs = db.q("SELECT * FROM change_requests WHERE business_id=? ORDER BY id", (b["id"],))
        cur = json.loads(b["preview_json"] or "{}")
        c = local.site_content(b, d) if d.get("postal") is not None else {}
        items.append({"b": b, "d": d, "reqs": reqs, "cur": cur, "c": c,
                      "note": local.change_ready_text(b, d) if b["contact_email"] else ""})
    return page("admin_changes.html", items=items, done=bool(done))


@app.post("/admin/local/changes/{bid}/save", dependencies=[Depends(admin)])
def admin_change_save(bid: int, tagline: str = Form(""), blurb: str = Form(""), about: str = Form(""),
                      services: str = Form(""), color: str = Form("")):
    b = db.q1("SELECT * FROM businesses WHERE id=?", (bid,))
    if not b:
        raise HTTPException(404)
    local.save_preview_changes(b, {"tagline": tagline, "blurb": blurb, "about": about, "services": services,
                                   "color": color})
    return RedirectResponse(f"/admin/local/changes#b{bid}", status_code=303)


@app.post("/admin/local/changes/{bid}/send", dependencies=[Depends(admin)])
def admin_change_send(bid: int, text: str = Form(...)):
    b = db.q1("SELECT * FROM businesses WHERE id=?", (bid,))
    if not b or not b["contact_email"]:
        raise HTTPException(404)
    d = local.lite_details(b) or {"name": ""}
    try:
        local.send_change_ready(b, text, d.get("name") or "")
    except emailer.SendBlocked as e:
        return msg("Not sent", str(e), 409)
    return RedirectResponse("/admin/local/changes", status_code=303)


@app.post("/admin/local/changes/{bid}/close", dependencies=[Depends(admin)])
def admin_change_close(bid: int):
    """Handled another way (Nikko replied himself): off the list, nothing sent."""
    db.ex("UPDATE change_requests SET status='done', done_at=? WHERE business_id=? AND status='new'", (db.iso(), bid))
    return RedirectResponse("/admin/local/changes", status_code=303)


@app.get("/admin/local", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_local(stage: str = "new", page_no: int = 0):
    where = STAGES.get(stage, STAGES["new"])
    rows = db.q(f"SELECT * FROM businesses WHERE stage IN {where} ORDER BY updated_at DESC LIMIT 26 OFFSET ?",
                (page_no * 25,))
    items = [{"b": b, "d": local.lite_details(b)} for b in rows[:25]]
    counts = {k: db.q1(f"SELECT COUNT(*) n FROM businesses WHERE stage IN {v}")["n"] for k, v in STAGES.items()}
    sold = sales()
    total = db.q1("SELECT COUNT(*) n, COALESCE(SUM(price_cents),0) c FROM orders WHERE status='paid'")
    return page("admin_local.html", rows=items, stage=stage, counts=counts, funnel=local.funnel(), need=needs_you(),
                sites=db.q("SELECT * FROM sites ORDER BY id DESC LIMIT 50"), page=page_no,
                page_next=len(rows) > 25, sales=sold, total=total, signups=signups(),
                domain_todo_n=sum(s["domain_todo"] == "needs_you" for s in sold), scene_test=scenes.results(),
                scene_examples=scene_examples())


def scene_examples() -> list[dict]:
    """One real business per trade, to look at in the 3D design (a staff look: never a visit, nothing is sent)."""
    out = {}
    for b in db.q("SELECT token, category, city, emails_sent FROM businesses WHERE stage IN ('approved','contacted','contact_found') "
                  "AND hold_reason IS NULL ORDER BY emails_sent, id DESC LIMIT 1500"):
        out.setdefault(scenes.trade(b["category"]), b)
    return [{"trade": out[t]["category"], "city": out[t]["city"], "url": f"/m/{out[t]['token']}?staff=1&look=3d"} for t in scenes.TRADES if t in out]


def _sale_site(sid: int):
    site = db.q1("SELECT * FROM sites WHERE id=?", (sid,))
    order = db.q1("SELECT * FROM orders WHERE id=?", (site["order_id"],)) if site else None
    if not site or not order or site["status"] != "live":
        return None, None, msg("Not found", "Only live sites have a web address to approve.", 404)
    return site, order, None


@app.post("/admin/sales/{sid}/domain-ok", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_domain_ok(sid: int):
    """Approve: the web address is bought (if it was the paid new .com) and connected. Emails the owner."""
    site, order, err = _sale_site(sid)
    if err:
        return err
    dom = site["domain"] or json.loads(site["content_json"] or "{}").get("requested_domain")
    if not dom:
        return msg("No web address", "This site has no web address to approve.", 400)
    db.update("sites", sid, {"domain": dom, "domain_status": "connected", "live_at": db.iso()})
    note = ""
    if order["email"]:
        url = f"https://{dom}"
        try:
            emailer.send("delivery", order["email"], f"Your web address is live: {dom}",
                         f'<p>Your website now opens at <a href="{url}">{dom}</a>.</p>'
                         f"<p>Put {url} as the website on your Google Business Profile so customers find it. "
                         "If it doesn't open for you yet, give it a few hours.</p>",
                         f"Your website now opens at {url}\n\nPut it as the website on your Google Business Profile so "
                         "customers find it. If it doesn't open for you yet, give it a few hours.", order_id=order["id"])
        except Exception as e:  # noqa: BLE001
            note = f"<br>The owner email didn't send: {escape(str(e)[:200])}"
    if note:
        return msg("Approved", f"{escape(dom)} is marked connected.{note}<br><a href='/admin/local#sales'>Back to sales</a>")
    return RedirectResponse("/admin/local#sales", status_code=303)


@app.post("/admin/sales/{sid}/domain-no", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_domain_no(sid: int):
    """Deny: we couldn't get the new .com they paid for. They pick another at /site-domain/<tok> (emailed)."""
    site, order, err = _sale_site(sid)
    if err:
        return err
    if order["addon"] != "domain":
        return msg("Not a new .com", "Deny is only for the paid new .com add-on. For their own domain, Approve once "
                   "it's connected.", 400)
    dom = site["domain"] or json.loads(site["content_json"] or "{}").get("requested_domain") or "that address"
    db.update("sites", sid, {"domain": None, "domain_status": "denied"})
    link = config.link(f"/site-domain/{order['upload_token']}")
    note = ""
    if order["email"]:
        try:
            emailer.send("delivery", order["email"], "Pick another web address for your site",
                         f"<p>We couldn't get {escape(dom)} for you: it's taken or isn't available at a normal price.</p>"
                         f'<p>Pick another address here. It\'s already paid for, and we set it up for you: '
                         f'<a href="{link}">{link}</a></p>',
                         f"We couldn't get {dom} for you: it's taken or isn't available at a normal price.\n\n"
                         f"Pick another address here. It's already paid for, and we set it up for you: {link}",
                         order_id=order["id"])
        except Exception as e:  # noqa: BLE001
            note = f"<br>The owner email didn't send: {escape(str(e)[:200])}. Their link: {escape(link)}"
    else:
        note = f"<br>No owner email on this order. Their link: {escape(link)}"
    if note:
        return msg("Denied", f"{escape(dom)} released.{note}<br><a href='/admin/local#sales'>Back to sales</a>")
    return RedirectResponse("/admin/local#sales", status_code=303)


@app.post("/admin/test-push", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_test_push():
    if not config.NTFY_TOPIC:
        return msg("Phone alerts are off", "Set NTFY_TOPIC on Render (and as a GitHub secret for the cron), then "
                   "subscribe to the same topic in the ntfy app.", 400)
    sales_link = config.admin_link("/admin/local#activity")
    ok = emailer.notify("Reelkix test alert", "Phone alerts work. Sign-ups and sales will show up like this.",
                        click=sales_link, tags="white_check_mark", actions=[("Open sales", sales_link)])
    return msg("Test sent" if ok else "Push failed",
               "Check your phone." if ok else "ntfy.sh didn't accept it. Try again in a minute.", 200 if ok else 502)


@app.get("/admin/local/wording", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_local_wording(stage: str = "new", limit: int = 40, offset: int = 0):
    """Wording check (copycheck.py) across live previews: what would be held, and why. Uses Places details calls."""
    where = STAGES.get(stage, STAGES["new"])
    rows = db.q(f"SELECT * FROM businesses WHERE stage IN {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                (min(limit, 100), offset))
    out, ok = [], 0
    for b in rows:
        d = local.live_details(b)
        if not d:
            out.append(f"<tr><td>{b['id']}</td><td>{escape(b['category'] or '')}</td><td>no live details</td></tr>")
            continue
        probs = local.copy_problems(b, d)
        ok += not probs
        out.append(f"<tr><td>{b['id']}</td><td>{escape(b['category'] or '')}</td><td>"
                   + ("OK" if not probs else "<br>".join(escape(p) for p in probs)) + "</td></tr>")
    return HTMLResponse(f"<h1>Wording check: {stage}</h1><p id=summary>{ok} of {len(rows)} pass</p>"
                        "<table border=1 cellpadding=4><tr><th>id</th><th>category</th><th>problems</th></tr>"
                        + "".join(out) + "</table>")


@app.post("/admin/local/scan", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_local_scan(searches: int = Form(3)):
    return msg("Local scan finished", str(escape(json.dumps(local.daily_scan(searches)))))


@app.post("/admin/local/send", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_local_send():
    return msg("Send finished", str(escape(json.dumps(local.send_due(ignore_hours=True)))))


@app.post("/admin/local/import", response_class=HTMLResponse, dependencies=[Depends(admin)])
async def admin_local_import(file: UploadFile = File(...), source: str = Form("lead source import")):
    res = local.import_leads(await file.read(), source)
    return msg("Import finished", f"Updated {res['updated']}.<br>" + "<br>".join(str(escape(e)) for e in res["errors"][:50]))


@app.post("/admin/local/{bid}/contact", dependencies=[Depends(admin)])
def admin_local_contact(bid: int, email: str = Form(...), source: str = Form(...), approve: str = Form("")):
    try:
        local.set_contact(bid, email, source, approve=bool(approve), reviewed=bool(approve))
    except ValueError as e:
        return msg("Couldn't save contact", str(escape(str(e))), 400)
    return RedirectResponse("/admin/local", status_code=303)


@app.get("/admin/site/{sid}", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_site_form(sid: int):
    site = db.q1("SELECT * FROM sites WHERE id=?", (sid,))
    if not site or site["status"] != "live":
        return msg("Not found", "Only live sites can be edited.", 404)
    c = json.loads(site["content_json"])
    f = {**c, "services": "\n".join(c.get("services") or []), "hours": "\n".join(c.get("hours") or []),
         "domain": site["domain"] or c.get("requested_domain") or ""}
    return page("admin_site.html", site=site, f=f)


@app.post("/admin/site/{sid}", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_site_save(sid: int, name: str = Form(...), tagline: str = Form(...), blurb: str = Form(...),
                    services: str = Form(...), phone: str = Form(""), email: str = Form(""), address: str = Form(""),
                    city: str = Form(""), maps_uri: str = Form(""), hours: str = Form(""), domain: str = Form(""),
                    assistant_on: str = Form("", alias="assistant"), video_url: str = Form(""), video_title: str = Form(""),
                    license_no: str = Form("")):
    site = db.q1("SELECT * FROM sites WHERE id=?", (sid,))
    if not site or site["status"] != "live":
        return msg("Not found", "Only live sites can be edited.", 404)
    c = json.loads(site["content_json"])
    c.update({"name": name.strip(), "tagline": tagline.strip(), "blurb": blurb.strip(),
              "services": [x.strip() for x in services.splitlines() if x.strip()][:12], "phone": phone.strip(),
              "email": email.strip() or None, "address": address.strip(), "city": city.strip(),
              "maps_uri": maps_uri.strip() if maps_uri.startswith("https://") else "",
              "hours": [x.strip() for x in hours.splitlines() if x.strip()], "license_no": license_no.strip()[:60]})
    c["video"] = sitepub.clean_video(video_url, video_title)
    if video_url.strip() and not c["video"]:
        return msg("Check the video", "It needs a title and a link like https://reelkix.com/media/name.mp4.", 400)
    dom = sitepub._clean_domain(domain) or None
    upd = {"content_json": json.dumps(c), "domain": dom, "live_at": db.iso(), "assistant": 1 if assistant_on else 0}
    if dom and dom != site["domain"] and domains.enabled():
        try:
            upd["domain_status"] = domains.connect(dom)
        except Exception as e:  # noqa: BLE001
            upd["domain_status"] = f"failed: {str(e)[:150]}"
    db.update("sites", sid, upd)
    res = sitepub.publish_safely()
    note = ("Published to the fast static host." if "deploy" in res else
            f"Saved. Static publish: {escape(json.dumps(res))}")
    if dom:
        note += (f"<br>Domain: ask the owner to add a CNAME for <code>www.{escape(dom)}</code> pointing to "
                 f"<code>{escape(config.CUSTOM_DOMAIN_TARGET)}</code> (and forward the bare domain to www at their registrar). "
                 "HTTPS is issued automatically once DNS resolves.")
    return msg("Site saved", f'<a href="/s/{escape(site["slug"])}" target="_blank">View site</a><br>{note}')


@app.post("/admin/local/{bid}/social", dependencies=[Depends(admin)])
def admin_local_social(bid: int, facebook: str = Form(""), instagram: str = Form(""), source: str = Form("")):
    try:
        local.set_social(bid, facebook, instagram, source)
    except ValueError as e:
        return msg("Couldn't save social links", str(escape(str(e))), 400)
    return RedirectResponse("/admin/local", status_code=303)


@app.post("/admin/local/{bid}/skip", dependencies=[Depends(admin)])
def admin_local_skip(bid: int):
    db.ex("UPDATE businesses SET stage='skipped', updated_at=? WHERE id=? AND stage NOT IN ('paid','optout')",
          (db.iso(), bid))
    return RedirectResponse("/admin/local", status_code=303)
