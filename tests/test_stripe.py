"""Real Stripe objects, offline: a signed webhook and the page after paying must record the order (2026-12-16: newer
stripe packages' objects are no longer dicts, so .get() on them failed and a paid checkout was lost).

    python tests/test_stripe.py
"""
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="stripe_test_"), "WORDING_GATE": "false", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw",
                   "EMAIL_DOMAIN_CHECK": "false", "PRICE_WEBSITE_CENTS": "29900", "ADMIN_EMAIL": "owner@example.com"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import stripe  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from creator_audit import app, config, db  # noqa: E402

db.init()
config.STRIPE_WEBHOOK_SECRET, config.STRIPE_SECRET_KEY = "whsec_offline_test", "sk_test_offline"
config.DEV_CHECKOUT = False
c = TestClient(app.app, raise_server_exceptions=False)


def biz(n: int) -> str:
    db.insert("businesses", {"place_id": f"ChIJstripe{n}", "category": "nail salon", "city": "Springfield MO", "stage": "built",
                             "token": f"stripetesttoken{n:04d}", "score": 50, "checks_json": "[]", "kind": "no_website",
                             "expires_at": "2099-01-01T00:00:00+00:00", "created_at": db.iso(), "updated_at": db.iso()})
    return f"stripetesttoken{n:04d}"


def session(sid: str, ref: str, **k) -> dict:
    return {"id": sid, "object": "checkout.session", "payment_status": "paid", "customer_details": {"email": "buyer@example.com"},
            "metadata": {"app": config.STRIPE_APP_TAG, "tier": "website", "ref": ref, "off": "5000"}, **k}


def hook(obj: dict, kind: str = "checkout.session.completed", secret: str = "whsec_offline_test"):
    body = json.dumps({"id": "evt_1", "object": "event", "type": kind, "data": {"object": obj}})
    t = int(time.time())
    sig = hmac.new(secret.encode(), f"{t}.{body}".encode(), hashlib.sha256).hexdigest()
    return c.post("/stripe/webhook", content=body, headers={"Stripe-Signature": f"t={t},v1={sig}"})


order = lambda sid: db.q1("SELECT * FROM orders WHERE stripe_session_id=?", (sid,))  # noqa: E731
n_orders = lambda: db.q1("SELECT COUNT(*) n FROM orders")["n"]  # noqa: E731

# 1. the webhook: order, price, buyer and the business marked paid; Stripe sends events twice
ref = biz(1)
for _ in range(2):
    assert hook(session("cs_1", ref)).status_code == 200
o = order("cs_1")
assert o and o["tier"] == "website" and o["price_cents"] == 24900 and o["email"] == "buyer@example.com" and n_orders() == 1
assert db.q1("SELECT stage FROM businesses WHERE token=?", (ref,))["stage"] == "paid"
# 2. not ours, not paid, no metadata, wrong signature: nothing recorded
assert hook(session("cs_x", ref, metadata={"app": "another"})).json().get("ignored")
for k in ({"metadata": None}, {"metadata": {}}, {"payment_status": "unpaid"}):
    assert hook(session("cs_y", ref, **k)).status_code == 200, k
assert hook(session("cs_z", ref), secret="whsec_wrong").status_code == 400
assert hook({"id": "cus_1", "object": "customer"}, "customer.created").status_code == 200
assert n_orders() == 1
# 3. the page after paying, when it's faster than the webhook; then the webhook finds the order already there
make = lambda d: stripe.checkout.Session.construct_from(d, "sk_test_offline")  # noqa: E731
ref2 = biz(2)
with mock.patch.object(stripe.checkout.Session, "retrieve", return_value=make(session("cs_2", ref2))):
    r = c.get("/checkout/success?session_id=cs_2", follow_redirects=False)
assert r.status_code == 303 and "/site-setup/" in r.headers["location"], r.status_code
assert order("cs_2")["price_cents"] == 24900 and order("cs_2")["email"] == "buyer@example.com"
assert hook(session("cs_2", ref2)).status_code == 200 and n_orders() == 2
for d, code in ((session("cs_3", ref2, metadata=None), 404), (session("cs_3", ref2, payment_status="unpaid"), 200),
                (session("cs_4", biz(4), customer_details=None), 303)):
    with mock.patch.object(stripe.checkout.Session, "retrieve", return_value=make(d)):
        assert c.get("/checkout/success?session_id=" + d["id"], follow_redirects=False).status_code == code, d["id"]
assert not order("cs_3") and order("cs_4")["email"] is None
# 4. a refund
listing = stripe.ListObject.construct_from({"object": "list", "data": [session("cs_1", ref)], "has_more": False}, "sk_test_offline")
with mock.patch.object(stripe.checkout.Session, "list", return_value=listing):
    assert hook({"id": "ch_1", "object": "charge", "payment_intent": "pi_1"}, "charge.refunded").status_code == 200
assert order("cs_1")["status"] == "refunded" and order("cs_2")["status"] != "refunded"
# 5. a paid checkout Stripe never managed to tell us about: the next pass records it, once; not ours / unpaid / too fresh stay out
now = int(time.time())
lost = [session("cs_lost", biz(5), created=now - 3600), session("cs_new", biz(6), created=now - 60), session("cs_un", biz(7), created=now - 3600, payment_status="unpaid"),
        session("cs_other", biz(8), created=now - 3600, metadata={"app": "another"}), session("cs_2", ref2, created=now - 3600)]
listing = stripe.ListObject.construct_from({"object": "list", "data": lost, "has_more": False}, "sk_test_offline")
before = n_orders()
with mock.patch.object(stripe.checkout.Session, "list", return_value=listing):
    assert app.reconcile_paid() == {"paid": 3, "recovered": 1} and app.reconcile_paid()["recovered"] == 0
assert order("cs_lost")["price_cents"] == 24900 and n_orders() == before + 1
assert hook(session("cs_slow", biz(9)), "checkout.session.async_payment_succeeded").status_code == 200 and order("cs_slow")
from creator_audit import tasks  # noqa: E402
assert tasks.TASKS[0][0] == "paid_orders"
# 6. a mail filter presses the button seconds after our email: it gets the Stripe page, but nothing is counted, nobody is alerted
from datetime import timedelta  # noqa: E402
from creator_audit import emailer, local  # noqa: E402
ref10, alerts = biz(10), []
get = lambda: db.q1("SELECT * FROM businesses WHERE token=?", (ref10,))  # noqa: E731
wrote = lambda s: db.ex("UPDATE businesses SET emails_sent=1, stage='contacted', last_emailed_at=? WHERE token=?", (db.iso(db.now() - timedelta(seconds=s)), ref10))  # noqa: E731
page = stripe.checkout.Session.construct_from({"id": "cs_t", "object": "checkout.session", "url": "https://checkout.stripe.com/x"}, "sk_test_offline")
with mock.patch.object(stripe.checkout.Session, "create", return_value=page), mock.patch.object(stripe.Coupon, "retrieve", return_value=None), \
        mock.patch.object(emailer, "alert", lambda *a, **k: alerts.append(a)):
    buy = lambda: c.post("/checkout", data={"tier": "website", "ref": ref10}, follow_redirects=False)  # noqa: E731
    wrote(6)
    local.record_link_open("/b/" + ref10)
    assert local.record_visit(get()) is False
    wrote(14)
    r = buy()
    assert r.headers.get("location") == "https://checkout.stripe.com/x", (r.status_code, r.headers.get("location"))
    b = get()
    assert not any((b["first_visit_at"], b["checkout_at"], b["link_opened_at"], b["visits"], alerts)) and b["robot_at"] and b["stage"] == "contacted"
    wrote(300)  # a person, later
    local.record_link_open("/b/" + ref10)
    assert local.record_visit(get()) is True and buy().status_code == 303
    b = get()
    assert b["first_visit_at"] and b["checkout_at"] and b["link_opened_at"] and b["stage"] == "visited" and len(alerts) == 1
print("ok, stripe", getattr(stripe, "VERSION", None) or stripe.version.VERSION)
