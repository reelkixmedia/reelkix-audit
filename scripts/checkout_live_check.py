"""Does the live buy button reach a working Stripe page? Clicks it in a real browser, never pays. PUBLIC log: no names.

1. The people who opened the checkout: did Stripe make their payment page, and did they try to pay?
2. A real preview page (staff view, not counted as a visit), its real buttons; the click is sent for a made-up business,
   so no real one is marked. The Stripe page must show the right price and a card form. Both pages are closed afterwards
   and the made-up business is deleted.
"""
import json
import re
import sys

import stripe
from playwright.sync_api import sync_playwright

from creator_audit import config, db, local

stripe.api_key = config.STRIPE_SECRET_KEY
plain = lambda o: json.loads(str(o))  # noqa: E731
db.init()
ok = True


def say(name, good, more=""):
    global ok
    ok &= bool(good)
    print("OK   " if good else "FAIL ", name, more)


try:
    a = plain(stripe.Account.retrieve())
    say("Stripe account may take payments", a.get("charges_enabled"), f"| payouts: {a.get('payouts_enabled')}")
except Exception as e:  # noqa: BLE001
    print("  -   account status not readable with this key:", type(e).__name__)

mine = {}
for s in stripe.checkout.Session.list(limit=100).auto_paging_iter():
    s = plain(s)
    if (s.get("metadata") or {}).get("app") == config.STRIPE_APP_TAG:
        mine.setdefault(s["metadata"].get("ref"), []).append(s)
people = db.q("SELECT * FROM businesses WHERE checkout_at IS NOT NULL ORDER BY checkout_at")
print("businesses that opened the checkout:", len(people), "| Stripe payment pages for them:", sum(p["token"] in mine for p in people))
for i, p in enumerate(people, 1):
    t = lambda k: db.parse_iso(p[k]) if p[k] else None  # noqa: E731
    after = lambda a, b: f"{(t(b) - t(a)).total_seconds():.0f} s" if t(a) and t(b) else "never"  # noqa: E731
    mail = (p["contact_email"] or "").rsplit("@", 1)[-1].lower()
    print(f"person {i}: checkout {p['checkout_at'][:16]} UTC | visits {p['visits']} | emails {p['emails_sent']} | {'free mailbox' if mail in ('gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'aol.com', 'icloud.com') else 'company mailbox'}"
          f" | last email -> link opened {after('last_emailed_at', 'link_opened_at')} | -> page {after('last_emailed_at', 'first_visit_at')}"
          f" | page -> price on screen {after('first_visit_at', 'price_seen_at')} | page -> checkout {after('first_visit_at', 'checkout_at')}")
    for s in mine.get(p["token"], []):
        tried = "?"
        if s.get("payment_intent"):
            try:
                pi = plain(stripe.PaymentIntent.retrieve(s["payment_intent"]))
                tried = f"{pi['status']}, error: {(pi.get('last_payment_error') or {}).get('code')}"
            except Exception as e:  # noqa: BLE001
                tried = type(e).__name__
        print(f"   Stripe page: {s['metadata'].get('tier')} ${s['amount_total'] / 100:.0f} | ways to pay: {', '.join(s.get('payment_method_types') or [])} | {s['status']}/{s['payment_status']} | typed an email: "
              f"{bool((s.get('customer_details') or {}).get('email'))} | payment tried: {tried if s.get('payment_intent') else 'no'}")

try:  # would Stripe take "no slow bank payments"?
    s = stripe.checkout.Session.create(mode="payment", success_url="https://reelkix.com", excluded_payment_method_types=["us_bank_account"],
                                       managed_payments={"enabled": False}, line_items=[{"quantity": 1, "price_data": {
                                           "currency": "usd", "unit_amount": 24900, "product_data": {"name": "check"}}}])
    print("without bank payments:", ", ".join(s.payment_method_types))
    stripe.checkout.Session.expire(s.id)
except Exception as e:  # noqa: BLE001
    print("without bank payments: refused,", type(e).__name__, str(getattr(e, "param", "")))

TOK = "checkoutlivetest" + db.token(8)
real = db.q1("SELECT token FROM businesses WHERE stage='built' AND kind='no_website' AND paid_at IS NULL AND hold_reason IS NULL AND expires_at>? ORDER BY id DESC LIMIT 1", (db.iso(),))
db.insert("businesses", {"place_id": "TEST-" + TOK, "category": "TEST, ignore this", "city": "Nowhere", "stage": "built", "token": TOK,
                         "score": 50, "checks_json": "[]", "kind": "no_website", "source": "social", "expires_at": "2099-01-01T00:00:00+00:00",
                         "created_at": db.iso(), "updated_at": db.iso()})
made = []
try:
    b = db.q1("SELECT * FROM businesses WHERE token=?", (TOK,))
    off = (local.email_offer(b) or {}).get("cents", 0)
    want = {"website": (local.website_price(b) - off) // 100, "website_pro": config.PRICE_WEBSITE_PRO // 100}
    with sync_playwright() as p:
        br = p.chromium.launch()
        for dev in ("iPhone 15", "Desktop Chrome"):
            for tier in ("website",) if dev == "iPhone 15" else ("website_pro",):  # each click alerts Nikko's phone
                cx = br.new_context(**p.devices[dev])
                pg = cx.new_page()
                pg.route("**/price-seen", lambda r: r.abort())
                pg.route("**/checkout", lambda r: r.continue_(post_data=re.sub(r"ref=[^&]*", "ref=" + TOK, r.request.post_data or "")))
                try:
                    pg.goto(f"https://reelkix.com/b/{real['token']}?staff=1", timeout=120000, wait_until="load")
                    f = pg.locator(f"form[action='/checkout']:has(input[value='{tier}'])")
                    label = f.locator("button").inner_text()
                    f.locator("button").click(timeout=15000)
                    pg.wait_for_url(re.compile(r"https://(checkout\.stripe\.com|pay\.)"), timeout=60000)
                    made.append(re.search(r"cs_live_\w+", pg.url).group(0))
                    form = None  # Stripe draws the form inside a frame, some seconds later
                    for _ in range(40):
                        form = next((f for f in pg.frames if f.locator("button:has-text('Pay')").count() and re.search(r"Payment method|Card", f.inner_text("body"))), None)
                        if form:
                            break
                        pg.wait_for_timeout(1000)
                    say(f"{dev}, {tier}: the button opens Stripe", True, f"| button: {re.sub(chr(10), ' ', label)}")
                    say(f"{dev}, {tier}: price on Stripe is ${want[tier]}", f"${want[tier]}.00" in pg.inner_text("body"))
                    say(f"{dev}, {tier}: the form with card and Pay button is there", form)
                    pg.wait_for_timeout(1500)
                    pg.screenshot(path=f"stripe_{tier}_{dev.split()[0]}.png", full_page=True)
                except Exception as e:  # noqa: BLE001
                    say(f"{dev}, {tier}", False, type(e).__name__ + " at " + re.sub(r"[?#].*|/b/\S+|/c/pay\S+", "", pg.url))
                cx.close()
        br.close()
finally:
    for sid in made:
        try:
            stripe.checkout.Session.expire(sid)
        except Exception as e:  # noqa: BLE001
            print("  -   a test page stays open until it expires by itself:", type(e).__name__)
    db.ex("DELETE FROM businesses WHERE token=?", (TOK,))
print("ALL OK" if ok else "SOMETHING FAILS")
sys.exit(not ok)
