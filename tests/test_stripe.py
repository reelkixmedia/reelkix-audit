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
print("ok, stripe", getattr(stripe, "VERSION", None) or stripe.version.VERSION)
