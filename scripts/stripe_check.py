"""Are paid checkouts recorded? Read-only, counts only (the Actions log is public).

1. Asks the live server with a signed made-up event for another product: it must answer 200 "ignored". Records nothing.
2. Paid Stripe checkouts with our tag that have no order row (a missed sale), and events Stripe couldn't deliver.
"""
import hashlib
import hmac
import json
import os
import time

import requests
import stripe

from creator_audit import config, db

HOST = os.environ.get("CHECK_HOST") or "https://reelkix-audit.onrender.com"
t = int(time.time())
body = json.dumps({"id": "evt_selfcheck", "object": "event", "type": "checkout.session.completed", "data": {"object": {
    "id": "cs_selfcheck", "object": "checkout.session", "payment_status": "paid", "metadata": {"app": "selfcheck_not_ours"}}}})
sig = hmac.new(config.STRIPE_WEBHOOK_SECRET.encode(), f"{t}.{body}".encode(), hashlib.sha256).hexdigest()
requests.get(HOST + "/healthz", timeout=120)  # wake it up
r = requests.post(HOST + "/stripe/webhook", data=body, headers={"Stripe-Signature": f"t={t},v1={sig}"}, timeout=120)
print("live server, signed event for another product:", r.status_code, "OK" if r.status_code == 200 else "FAILS")

stripe.api_key = config.STRIPE_SECRET_KEY
plain = lambda o: json.loads(str(o))  # noqa: E731


def part(name, fn):
    try:
        print(name, fn())
    except Exception as e:  # noqa: BLE001  the type only: a message could hold an id
        print(name, "could not be read:", type(e).__name__)


def paid():
    n = ours = missing = 0
    for s in stripe.checkout.Session.list(limit=100, status="complete").auto_paging_iter():
        s = plain(s)
        n += 1
        if s.get("payment_status") != "paid" or (s.get("metadata") or {}).get("app") != config.STRIPE_APP_TAG:
            continue
        ours += 1
        missing += not db.q1("SELECT 1 FROM orders WHERE stripe_session_id=?", (s["id"],))
    return {"completed_in_stripe": n, "ours_and_paid": ours, "ours_without_an_order": missing}


def events():
    n = waiting = 0
    for e in stripe.Event.list(limit=100, type="checkout.session.completed").auto_paging_iter():
        e = plain(e)
        n += 1
        waiting += (e.get("pending_webhooks") or 0) > 0
    return {"last_30_days": n, "not_delivered_everywhere": waiting}


def hooks():
    out = [plain(w) for w in stripe.WebhookEndpoint.list(limit=100).data]
    mine = [w for w in out if "/stripe/webhook" in (w.get("url") or "")]
    return {"endpoints": len(out), "this_server": len(mine), "switched_on": sum(w.get("status") == "enabled" for w in mine)}


print("key:", "live" if config.STRIPE_SECRET_KEY.startswith(("sk_live_", "rk_live_")) else "test or missing")
part("checkouts:", paid)
part("events:", events)
part("webhooks:", hooks)
print("orders in our database:", db.q1("SELECT COUNT(*) n FROM orders")["n"])
