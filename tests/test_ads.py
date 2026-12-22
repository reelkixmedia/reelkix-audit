"""Offline test of the spec product ad engine (adspec.py + app_ads.py): finding stores, reading a store from its own
public JSON, the ad plan, the render slot (with a stand-in video maker), hosting, the private ad page, the change
box, checkout gating, the gated emails and reply routing. No network.

    python tests/test_ads.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="ads_test_")
os.environ.update({"DATA_DIR": TMP, "CREATOR_LANE_ON": "true", "CLIP_LANE_ON": "true", "WORDING_GATE": "false", "EMAIL_DOMAIN_CHECK": "false", "HOLD_RISKY_ADDRESSES": "false", "GOOGLE_PLACES_API_KEY": "fake", "YOUTUBE_API_KEY": "fake", "ANTHROPIC_API_KEY": "",
                   "STRIPE_SECRET_KEY": "", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw", "BASE_URL": "http://testserver",
                   "ADMIN_EMAIL": "o@example.com", "ADS_FETCH_GAP_S": "0", "ADS_SEND": "false",
                   "ADS_PRICE_CENTS": "0", "ZOHO_APP_PASSWORD": ""})
if os.environ.get("TEST_DATABASE_URL"):
    os.environ.update({"DATABASE_URL": os.environ["TEST_DATABASE_URL"], "ALLOW_DEV_CHECKOUT": "true", "ALLOW_OUTBOX": "true"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from creator_audit import adspec, config, db, emailer, emailshots, local, replies, sitecheck  # noqa: E402
from creator_audit.app import app  # noqa: E402

AUTH = ("admin", "pw")

DESC = ("<p>Our best-selling mask, loved by thousands.</p><ul><li>Melts into skin in minutes</li>"
        "<li>Vegan and cruelty-free</li><li>Free shipping on orders over $50</li><li>Clinically proven to heal acne</li>"
        "<li>Size: 50 ml</li><li>Glow you can see</li></ul><p>Visit https://x.com for more.</p>")


def _product(i: int, handle: str, price: str = "29.99", compare: str | None = None, images: int = 3,
             title: str | None = None, ptype: str = "Skincare") -> dict:
    return {"id": i, "title": title or f"BioCollagen Melt Mask - {handle}", "handle": handle, "body_html": DESC,
            "product_type": ptype, "updated_at": "2026-12-01T10:00:00-05:00",
            "variants": [{"price": price, "compare_at_price": compare, "available": True}],
            "images": [{"src": f"https://example.com/{handle}_{n}.jpg", "width": 1200, "height": 1200}
                       for n in range(images)]}


PRODUCTS = {"products": [_product(1, "gift-card", title="Gift Card"), _product(2, "lip-balm", "12.00", images=1),
                         _product(3, "melt-mask", "29.99", "39.99", images=4), _product(4, "serum", "0.00")]}
HOME = ('<html><head><title>Glow Co</title><meta name="theme-color" content="#7a3cff">'
        '<meta property="og:description" content="Skincare that melts in."></head><body>'
        '<img src="/logo.png" alt="Glow Co logo"><a href="/collections/all/products/melt-mask">Melt mask</a>'
        '<a href="/products/lip-balm">Lip balm</a><a href="https://instagram.com/glowco">IG</a>'
        '<footer>Questions? <a href="mailto:hello@glowco.example">hello@glowco.example</a></footer>'
        '<p>' + "Real words about the store for the page reader. " * 12 + '</p></body></html>')


def fake_web(pages: dict):
    """_Reader._raw replacement: (final_url, text, status, x-wp-total) from a dict of url -> text|(status, text)."""
    def raw(self, url, accept, max_bytes=3_000_000):
        self.requests += 1
        hit = pages.get(url)
        if hit is None:
            return url, "", 404, ""
        status, text = hit if isinstance(hit, tuple) else (200, hit)
        return url, text if isinstance(text, str) else json.dumps(text), status, ""
    return raw


def store_pages(host="glowco.myshopify.com", domain="glowco.example", country="US", province="Florida", count=12,
                home=HOME):
    return {f"https://{host}/meta.json": {"name": "Glow Co", "domain": domain, "country": country,
                                          "province": province, "currency": "USD",
                                          "published_products_count": count, "myshopify_domain": host,
                                          "description": "Skincare that melts in."},
            f"https://{domain}/products.json?limit=100": PRODUCTS,
            f"https://{domain}/products/melt-mask": product_page(),
            f"https://{domain}/": home}


def product_page(n="212", stars="4.8", name="BioCollagen Melt Mask - melt-mask", best=None):
    rating = {"ratingValue": stars, "reviewCount": n} | ({"bestRating": best} if best else {})
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "Organization", "name": "Glow Co", "aggregateRating": {"ratingValue": "5", "reviewCount": "9999"}},
        {"@type": "Product", "name": name, "aggregateRating": rating}]}
    return f'<html><script type="application/ld+json">{json.dumps(ld)}</script></html>'


def test_words_and_plan():
    db.init()
    w = adspec.words_from(DESC, "BioCollagen Melt Mask")
    assert w == ["Melts into skin in minutes", "Vegan and cruelty-free", "Glow you can see"], w
    assert adspec.short_title("BioCollagen Melt Mask - 50ml | Glow Co") == "BioCollagen Melt Mask"
    assert adspec.short_title("Sardines - Freeze-Dried Treats for Dogs & Cats") == "Sardines - Freeze-Dried Treats"
    assert adspec.words_from("<ul><li>Key Features</li><li>Impression Guide</li><li>Want the whole story?</li>"
                             "<li>Loved by dogs and cats</li></ul>") == ["Loved by dogs and cats"], "no headings"
    assert adspec.shopify_product(_product(9, "denture", title="Flexible Partial Denture"), "d.example", "USD") is None
    assert adspec.shopify_product(_product(9, "serum", title="Vitamin C Glow Serum"), "d.example", "USD")
    assert adspec.money(29.99) == "$29.99" and adspec.money(30.0) == "$30" and adspec.money(5, "EUR") == "€5"
    prods = [x for x in (adspec.shopify_product(p, "glowco.example", "USD") for p in PRODUCTS["products"]) if x]
    assert [p["handle"] for p in prods] == ["lip-balm", "melt-mask"], "gift card + $0 product dropped"
    mask = prods[1]
    assert mask["compare_at"] == 39.99 and mask["price"] == 29.99 and len(mask["images"]) == 4
    order = adspec.home_order([("/collections/all/products/melt-mask", ""), ("/products/lip-balm", "")],
                              "https://glowco.example/")
    assert order == ["melt-mask", "lip-balm"]
    store = {"name": "Glow Co", "domain": "glowco.example", "logo": "https://example.com/logo.png", "color": "#7a3cff",
             "socials": {}}
    plan = adspec.make_plan(store, mask)
    assert plan["style"] == "offer" and plan["seconds"] == 15 and plan["music"]["mood"] == "soft"
    texts = [s["text"] for s in plan["scenes"]]
    assert texts == ["BioCollagen Melt Mask", "Melts into skin in minutes", "Vegan and cruelty-free", "$29.99", "Glow Co"]
    assert plan["scenes"][3]["was"] == "$39.99" and plan["scenes"][-1]["sub"] == "glowco.example"
    assert plan["scenes"][-1]["t1"] == 15.0 and all(s["required"] for s in plan["sizes"])
    # options at different prices: the cheapest one is "From", never the product's price (2026-12-15 fact check)
    p2 = _product(8, "set")
    p2["variants"].append({"price": "59.00", "available": True})
    two = adspec.shopify_product(p2, "glowco.example", "USD")
    assert adspec.make_plan(store, two)["scenes"][3]["text"] == "From $29.99" and not mask["price_from"]
    assert two["price_option"] == "" and [o["price"] for o in two["options"]] == [29.99, 59.0]
    assert "Vegan and cruelty-free" in adspec.make_plan(store, two)["check"]["description"]
    woo = {"name": "Mug", "prices": {"price": "2000", "regular_price": "2000", "currency_minor_unit": 2, "currency_code": "USD",
                                     "price_range": {"min_amount": "2000", "max_amount": "6000"}},
           "images": [{"src": "https://example.com/m.jpg"}]}
    assert adspec.price_text(adspec.woo_product(woo)) == "From $20"
    woo["prices"]["price_range"] = None
    assert adspec.price_text(adspec.woo_product(woo)) == "$20"
    # scene times scale with ADS_SECONDS
    config.ADS_SECONDS = 20
    assert adspec.make_plan(store, mask)["scenes"][-1]["t1"] == 20.0
    config.ADS_SECONDS = 15
    print("words + plan OK")


def test_targeting():
    db.init()
    p = adspec.shopify_product(_product(3, "melt-mask", images=4) | {"tags": ["Stocking Stuffer"]}, "g.example", "USD")
    assert adspec.page_reviews(product_page(), p) == (212, 4.8), "the product's reviews, not the shop's"
    assert adspec.page_reviews(product_page(name="Another thing"), p) == (0, 0.0)
    assert adspec.page_reviews(product_page(n="1,204", stars="96", best="100"), p) == (1204, 4.8)
    badge = ("<div class='jdgm-widget' data-id='7'></div><div class='jdgm-widget' data-id='3'><div data-average-rating='4.61' "
             "data-number-of-reviews='88'></div></div><div class=\"loox-rating\" data-id=\"9\" data-rating=\"4.9\" data-raters=\"40\">")
    assert adspec.badge_reviews(badge, "3") == (88, 4.61) and adspec.badge_reviews(badge, "9") == (40, 4.9)
    assert adspec.badge_reviews(badge, "7") == (0, 0.0), "never the next product's stars"
    assert adspec.proven(25, 4.0) and not adspec.proven(24, 5) and not adspec.proven(400, 3.9) and not adspec.proven(50, 48)
    # fit: price, photos, size, clothes; sold out = no product
    assert adspec.suitable(p) and not adspec.suitable({**p, "price": 14.99}) and not adspec.suitable({**p, "price": 151})
    assert not adspec.suitable({**p, "images": p["images"][:1]}) and not adspec.suitable({**p, "title": "Cozy Hoodie"})
    assert not adspec.suitable({**p, "images": [{"src": "x", "w": 600, "h": 800}] * 3})
    gone = _product(5, "gone")
    gone["variants"][0]["available"] = False
    assert adspec.shopify_product(gone, "g.example", "USD") is None
    for bad in ("Hapé Blend", "Rapé", "Nukini", "Superfood Greens Powder", "Postpartum Tonic"):
        assert adspec.shopify_product(_product(9, "x", title=bad), "g.example", "USD") is None, bad
    assert adspec.shopify_product(_product(9, "x", title="Star Shaped Grape Candle"), "g.example", "USD")
    # labels + order
    links = [("/collections/holiday-gifts", "Shop"), ("/collections/best-sellers", "Top")]
    t = adspec.targeting({**p, "reviews": 212, "stars": 4.8}, links, "<script>fbq('init')</script>", ["a", "melt-mask"], False)
    assert t["gift"] == "product" and t["tracking_code_seen"] and t["best_seller_place"] == 2, t
    assert adspec.targeting({**p, "tags": "", "reviews": 1, "stars": 1}, links, "", [], False)["gift"] == "store"
    assert adspec.targeting({**p, "tags": "gift card", "reviews": 1, "stars": 1}, [], "", [], False)["gift"] is None
    assert adspec.best_seller_path(links, "https://g.example/") == "/collections/best-sellers"
    assert adspec.best_seller_path([("https://other.example/collections/best-sellers", "")], "https://g.example/") is None

    def prod(price=30, **kw):
        return {"price": price, "target": {"gift": None, "tracking_code_seen": False, "kind": None, "reviews": 50, **kw}}
    xmas, jan = adspec.date(2026, 12, 16), adspec.date(2027, 1, 5)
    gift, quiet = prod(gift="product", tracking_code_seen=True), prod(reviews=900)
    loud, pricey = prod(tracking_code_seen=True, reviews=9000), prod(140, gift="product")
    order = sorted([loud, pricey, quiet, gift], key=lambda x: adspec.rank_key(x, xmas))
    assert order[0] is gift and order[1] is quiet and order[-1] is loud
    assert min([gift, quiet], key=lambda x: adspec.rank_key(x, jan)) is quiet, "gifts stop leading after Christmas"
    # robots: wildcards count
    rob = ("User-agent: *\nDisallow: /collections/*sort_by*\nDisallow: /cart\nAllow: /cart/ok$\n\n"
           "User-agent: BadBot\nDisallow: /")

    def ok(path, ua=sitecheck.UA):
        return adspec.robots_ok(rob, path, ua)
    assert not ok("/collections/all?sort_by=best-selling") and ok("/collections/all/products.json") and not ok("/cart/x")
    assert ok("/cart/ok") and not ok("/", "BadBot/1.0") and adspec.robots_ok("", "/x", "y")
    print("targeting OK")


def test_discovery():
    db.init()
    lines = "\n".join(json.dumps(x) for x in [
        {"url": "https://a1b2c3.myshopify.com/", "status": "301", "redirect": "https://glowshop.com/"},
        {"url": "https://a1b2c3.myshopify.com/products/x", "status": "301", "redirect": "https://glowshop.com/products/x"},
        {"url": "https://dd44.myshopify.com/", "status": "301", "redirect": "https://laden.de/"},
        {"url": "https://ee55.myshopify.com/", "status": "301", "redirect": "https://admin.shopify.com/store/ee55"},
        {"url": "https://ff66.myshopify.com/", "status": "200"},
        {"url": "https://gg77.myshopify.com/", "status": "301", "redirect": "https://brand.co/"},
    ]) + "\n{broken"
    assert adspec.cc_hosts(lines) == ["a1b2c3.myshopify.com", "gg77.myshopify.com"], adspec.cc_hosts(lines)
    assert adspec.add_candidate("https://www.Shop.Example/path", "import") and not adspec.add_candidate("shop.example", "x")
    assert adspec.import_hosts("one.example, two.example\nthree.example") == 3
    # the website scan: a decent site that's also a shop becomes a candidate (no extra request)
    html = '<script src="https://cdn.shopify.com/s/x.js"></script>'
    assert sitecheck.platform(html) == "shopify"
    assert sitecheck.platform('<body class="woocommerce-page">') == "woocommerce"
    assert sitecheck.platform("<p>plain</p>") is None
    assert adspec.from_scan({"platform": "shopify", "domain": "scanshop.example"})
    assert not adspec.from_scan({"platform": None, "domain": "plain.example"})
    print("discovery OK")


def test_read_store():
    db.init()
    orig = adspec._Reader._raw
    try:
        adspec._Reader._raw = fake_web(store_pages())
        bid = adspec.read_store("glowco.myshopify.com", "commoncrawl")
        b = db.q1("SELECT * FROM ad_brands WHERE id=?", (bid,))
        assert b["domain"] == "glowco.example" and b["region"] == "FL" and b["stage"] == "planned"
        assert b["contact_email"] == "hello@glowco.example" and b["products_count"] == 12
        p, store = json.loads(b["product_json"]), json.loads(b["store_json"])
        assert p["handle"] == "melt-mask" and store["color"] == "#7a3cff" and store["logo"].endswith("/logo.png")
        assert store["socials"].get("instagram")
        # skips
        for kw, why in ((dict(country="CA", host="c.myshopify.com", domain="c.example"), "country"),
                        (dict(count=1, host="s.myshopify.com", domain="s.example"), "size"),
                        (dict(host="n.myshopify.com", domain="n.example", home=HOME.replace("mailto:", "x:")
                              .replace("hello@glowco.example", "")), "no_email"),
                        (dict(host="q.myshopify.com", domain="q.example"), "no_reviews"),
                        (dict(), "duplicate")):
            pages = store_pages(**kw)
            if why == "no_reviews":
                pages["https://q.example/products/melt-mask"] = product_page(n="3")
            adspec._Reader._raw = fake_web(pages)
            try:
                adspec.read_store(kw.get("host", "glowco.myshopify.com"), "commoncrawl")
                raise AssertionError(f"expected skip {why}")
            except adspec.Skip as e:
                assert e.why == why, (e.why, why)
        assert p["target"]["reviews"] == 212 and adspec.ranked()[0]["id"] == bid
        # the full product data for the fact check
        url = "https://glowco.example/products/melt-mask"
        adspec._Reader._raw = fake_web({url + ".js": {"variants": [{"title": "One", "price": 2999}]}})
        assert adspec.export_details(str(Path(TMP) / "det"), [bid, 99999]) == 1
        det = json.loads((Path(TMP) / "det" / f"ad_{bid}_details.json").read_text("utf-8"))
        assert det["js"]["variants"][0]["title"] == "One" and det["json"] is None
        # a plan from before the targeting is read again: same row and email, and dropped when nothing proves it sells
        old = {k: v for k, v in p.items() if k != "target"}
        db.update("ad_brands", bid, {"product_json": json.dumps(old)})
        assert not adspec.ranked()
        adspec._Reader._raw = fake_web({k.replace("glowco.myshopify.com", "glowco.example"): v
                                        for k, v in store_pages().items()})
        assert adspec.read_candidates(limit=1, budget_s=60)["planned"] == 1 and adspec.ranked()[0]["id"] == bid
        db.update("ad_brands", bid, {"product_json": json.dumps(old)})
        adspec._Reader._raw = fake_web({"https://glowco.example/meta.json": (404, "")})
        assert adspec.read_candidates(limit=1, budget_s=60)["not_shopify"] == 1
        assert db.q1("SELECT skip_reason FROM ad_brands WHERE id=?", (bid,))["skip_reason"] == "not_shopify"
        # a store the website lane already pitches is left alone
        now = db.iso()
        db.insert("businesses", {"place_id": "p_ads_1", "token": db.token(), "site_url": "https://webshop.example/",
                                 "created_at": now, "updated_at": now})
        adspec._Reader._raw = fake_web(store_pages(host="w.myshopify.com", domain="webshop.example"))
        try:
            adspec.read_store("w.myshopify.com")
            raise AssertionError("website lane store read")
        except adspec.Skip as e:
            assert e.why == "website_lane"
        # 429 twice = stop the pass, the store stays queued
        adspec._Reader._raw = fake_web({"https://rl.myshopify.com/robots.txt": "", "https://rl.myshopify.com/meta.json":
                                        (429, "slow down")})
        adspec.add_candidate("rl.myshopify.com", "commoncrawl")
        orig_sleep = adspec.time.sleep
        adspec.time.sleep = lambda s: None
        try:
            def raw429(self, url, accept, max_bytes=3_000_000):
                raise adspec.RateLimited()
            adspec._Reader._raw = raw429
            st = adspec.read_candidates(limit=50, budget_s=60)
        finally:
            adspec.time.sleep = orig_sleep
        assert st.get("rate_limited") == 1
        assert db.q1("SELECT status FROM ad_candidates WHERE host='rl.myshopify.com'")["status"] == "new"
    finally:
        adspec._Reader._raw = orig
    print("read store OK")


def test_find_task_public_logs():
    db.init()
    orig_raw, orig_cc = adspec._Reader._raw, adspec.discover_cc
    try:
        adspec.discover_cc = lambda pages=None: {"cc_pages": 0, "cc_added": 0}
        adspec.add_candidate("logtest.myshopify.com", "commoncrawl")
        adspec._Reader._raw = fake_web(store_pages(host="logtest.myshopify.com", domain="logtest.example"))
        db.ex("UPDATE ad_candidates SET status='done' WHERE host!='logtest.myshopify.com'")
        res = adspec.find()
        assert res["planned"] == 1, res
        text = json.dumps(res) + json.dumps(adspec.summary(), default=str)
        assert "logtest" not in text and "@" not in text, "task results and logs carry counts only"
        adspec._set_state("batch_until", db.iso(db.now() + adspec.timedelta(minutes=5)))
        assert "skipped" in adspec.find(), "one reader at a time"
        adspec._set_state("batch_until", None)
        assert adspec.batch(1, 1)["ready"] == 1 and not adspec._state("batch_until")
        config.ADS_FIND = False
        assert "skipped" in adspec.find()
        config.ADS_FIND = True
    finally:
        adspec._Reader._raw, adspec.discover_cc = orig_raw, orig_cc
    print("find task OK")


MAKER = r'''
import json, subprocess, sys, pathlib
job = pathlib.Path(sys.argv[1])
plan = json.loads((job / "plan.json").read_text())
assert plan["images"][0]["file"] == "images/0.jpg" and (job / "images/0.jpg").exists()
if plan["brand"]["name"] == "FAIL":
    sys.exit(3)
for size in plan["sizes"]:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "2", "-f", "lavfi", "-i",
                    f"testsrc=size={size['w']}x{size['h']}:rate=4", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", str(plan["seconds"]), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(job / "out" / size["file"])], check=True)
if plan["brand"]["name"] != "NO MUSIC":
    (job / "out" / "music.txt").write_text("Test Track | our own")
'''


def _planned(name: str, domain: str) -> dict:
    store = {"name": name, "domain": domain, "logo": "https://example.com/logo.png", "color": "#7a3cff", "socials": {}}
    hero = adspec.shopify_product(PRODUCTS["products"][2], domain, "USD")
    hero["target"] = {"reviews": 212, "stars": 4.8, "gift": None, "tracking_code_seen": False, "kind": None}
    bid = adspec._save(store | {"platform": "shopify"}, hero, f"hi@{domain}", "site", "commoncrawl", "US", "FL", 12)
    return db.q1("SELECT * FROM ad_brands WHERE id=?", (bid,))


def test_render_slot():
    db.init()
    db.ex("UPDATE ad_brands SET stage='skipped'")
    assert "skipped" in adspec.render_pending(), "no video maker yet = nothing happens"
    if not shutil.which("ffmpeg"):
        print("render slot: SKIPPED (no ffmpeg here)")
        return
    ok = _planned("Render Co", "render.example")
    bad = _planned("FAIL", "fail.example")
    maker = Path(TMP) / "maker.py"
    maker.write_text(MAKER, encoding="utf-8")
    cmd = f'"{sys.executable}" "{maker}" {{job}}'
    st = adspec.render_pending(cmd, limit=5, upload=False)
    assert st == {"rendered": 1, "failed": 1}, st
    assert "exit 3" in db.q1("SELECT render_error FROM ad_brands WHERE id=?", (bad["id"],))["render_error"]
    # job folders by hand
    jobs = adspec.export_jobs(str(Path(TMP) / "jobs"), 5)
    assert jobs and json.loads((Path(jobs[0]) / "plan.json").read_text())["scenes"][0]["image"] == 0
    # with hosting: deploy is stubbed (no Cloudflare in tests); the files are recorded and the ad is marked rendered
    sent = {}
    orig = emailshots.deploy
    emailshots.deploy = lambda files: sent.update(files)
    config.CLOUDFLARE_API_TOKEN, config.CLOUDFLARE_ACCOUNT_ID = "t", "a"
    try:
        db.ex("UPDATE ad_brands SET render_error=NULL, render_attempts=0 WHERE id=?", (bad["id"],))
        db.ex("UPDATE ad_brands SET stage='skipped' WHERE id=?", (bad["id"],))
        st = adspec.render_pending(cmd, limit=5)
        assert st == {"rendered": 0, "failed": 0, "held": 1} and not sent, "no fact check = nothing is uploaded"
        assert adspec.render_pending(cmd, limit=5)["held"] == 1
        old = db.q1("SELECT product_json FROM ad_brands WHERE id=?", (ok["id"],))["product_json"]
        db.update("ad_brands", ok["id"], {"product_json": old.replace('"target"', '"x"')})
        assert adspec.render_pending(cmd, limit=5) == {"rendered": 0, "failed": 0}, "a plan without proof that it sells waits"
        db.update("ad_brands", ok["id"], {"product_json": old})
        waits = Path(config.DATA_DIR) / "ads_to_check"
        three = [(waits / f"{n}_{ok['id']}.mp4").read_bytes() for n in ("ad", "ad_square", "ad_wide")]
        assert adspec.render_pending(cmd, limit=5)["held"] == 1, "still waiting"
        rel = Path(TMP) / "released.json"
        config.VIDEO_RELEASED_LIST = str(rel)
        rel.write_text(json.dumps({hashlib.sha256(three[0]).hexdigest(): {}}), encoding="utf-8")
        assert adspec.render_pending(cmd, limit=5)["held"] == 1 and not sent, "every size a buyer gets is checked"
        rel.write_text(json.dumps({hashlib.sha256(x).hexdigest(): {"name": "test"} for x in three}), encoding="utf-8")
        st = adspec.render_pending(cmd, limit=5)
        assert sorted(v for k, v in sent.items() if k.endswith(".mp4")) == sorted(three), "the checked files go out"
        assert not list(waits.iterdir())
    finally:
        config.VIDEO_RELEASED_LIST = ""
        emailshots.deploy = orig
        config.CLOUDFLARE_API_TOKEN, config.CLOUDFLARE_ACCOUNT_ID = "", ""
    assert st["rendered"] == 1, st
    b = db.q1("SELECT * FROM ad_brands WHERE id=?", (ok["id"],))
    assert b["stage"] == "rendered" and b["video_key"] and b["render_attempts"] == 1
    exts = sorted(p.rsplit(".", 1)[1] for p in sent)
    assert exts == ["gif", "jpg", "mp4", "mp4", "mp4"], exts
    assert json.loads(b["plan_json"])["music"]["used"] == "Test Track | our own"
    assert len(sent[f"/i/{b['video_key']}.gif"]) <= 1_000_000
    man = emailshots.live_manifest()
    assert f"/i/{b['video_key']}.mp4" in man
    # deleted: the files go offline right away (or on the next scheduler pass when the secrets aren't here)
    adspec.optout(b, "test")
    assert f"/i/{b['video_key']}.mp4" not in emailshots.live_manifest(), "deleted ads leave the next deployment"
    n = db.q1("SELECT COUNT(*) AS n FROM shot_files WHERE ad_brand_id=?", (b["id"],))["n"]
    deploys = []
    emailshots.deploy = lambda files: deploys.append(files)
    config.CLOUDFLARE_API_TOKEN, config.CLOUDFLARE_ACCOUNT_ID = "t", "a"
    try:
        assert n == 5 and adspec.expire()["files_down"] == 5 and deploys == [{}]
        assert adspec.expire()["files_down"] == 0 and len(deploys) == 1, "once"
    finally:
        emailshots.deploy = orig
        config.CLOUDFLARE_API_TOKEN, config.CLOUDFLARE_ACCOUNT_ID = "", ""
    # what the page sells is enforced: exact pixels, 14-16 s, three sizes, a named music licence
    out = Path(TMP) / "enforce"
    out.mkdir()

    def make(name, w, h, secs):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "2", "-f", "lavfi", "-i",
                        f"testsrc=size={w}x{h}:rate=2", "-t", str(secs), "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", str(out / name)], check=True)
    make("ad.mp4", 1080, 1920, 12)
    assert "15 s expected" in adspec.check_ad(out)
    make("ad.mp4", 720, 1280, 15)
    assert "1080x1920 expected" in adspec.check_ad(out)
    make("ad.mp4", 1080, 1920, 15)
    assert adspec.check_video(out / "ad.mp4") is None and "music.txt" in adspec.check_ad(out), "vertical only (12-20)"
    make("ad_square.mp4", 1080, 1080, 12)
    assert "15 s expected" in adspec.check_ad(out), "an extra size that was made is checked too"
    make("ad_square.mp4", 1080, 1080, 15)
    make("ad_wide.mp4", 1920, 1080, 15)
    assert "music.txt" in adspec.check_ad(out)
    (out / "music.txt").write_text("x | y")
    assert adspec.check_ad(out) is None
    print("render slot OK")


def test_ad_page_and_checkout():
    db.init()
    c = TestClient(app)
    b = _planned("Page Co", "page.example")
    r = c.get(f"/ad/{b['token']}?staff=1")
    assert r.status_code == 200 and "being made" in r.text and "Get my ad" not in r.text
    assert r.headers.get("x-robots-tag", "").startswith("noindex")
    assert db.q1("SELECT visits FROM ad_brands WHERE id=?", (b["id"],))["visits"] == 0, "staff looks don't count"
    key = emailshots.key_for(b["token"], "ad1")
    db.update("ad_brands", b["id"], {"video_key": key, "stage": "rendered", "rendered_at": db.iso()})
    r = c.get(f"/ad/{b['token']}")
    assert f"/i/{key}.mp4" in r.text and "<video" in r.text and "Get my ad" not in r.text, "no price = no buy button"
    assert db.q1("SELECT stage, visits FROM ad_brands WHERE id=?", (b["id"],))["stage"] == "visited"
    assert c.post(f"/ad/{b['token']}/buy").status_code == 400, "checkout closed until a price is set"
    # change box: saved + Nikko told; the bot field and staff tests save nothing
    r = c.post(f"/ad/{b['token']}/change", data={"message": "Use the blue one please"},
               headers={"Accept": "application/json"})
    assert r.json() == {"ok": True}
    c.post(f"/ad/{b['token']}/change", data={"message": "spam", "website": "x"}, headers={"Accept": "application/json"})
    c.post(f"/ad/{b['token']}/change", data={"message": "staff try", "staff": "1"}, headers={"Accept": "application/json"})
    reqs = db.q("SELECT * FROM ad_requests WHERE brand_id=?", (b["id"],))
    assert [x["message"] for x in reqs] == ["Use the blue one please"]
    # ?paid=1 alone unlocks nothing
    assert "Here are your files" not in c.get(f"/ad/{b['token']}?paid=1&staff=1").text
    # price set -> dev checkout -> paid -> files on the page, order recorded, success page finds its way back
    config.ADS_PRICE_CENTS = 9900
    try:
        assert "Get my ad" not in c.get(f"/ad/{b['token']}?staff=1").text, "a change is open: they'd buy the old ad"
        db.ex("UPDATE ad_requests SET status='done' WHERE brand_id=?", (b["id"],))
        r = c.get(f"/ad/{b['token']}?staff=1")
        assert "Get my ad · $99" in r.text and "square and wide" not in r.text, "vertical only (12-20)"
        assert "Can you use my own video instead?" in r.text and "Nothing else was added about your product." in r.text
        r = c.post(f"/ad/{b['token']}/buy", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("?paid=1")
        assert db.q1("SELECT stage FROM ad_brands WHERE id=?", (b["id"],))["stage"] == "paid"
        r = c.get(f"/ad/{b['token']}?paid=1&staff=1")
        assert "Thank you! Here are your files" in r.text and f"/i/{key}.mp4" in r.text
        order = db.q1("SELECT * FROM orders WHERE tier='product_ad'")
        from creator_audit.app import _after_payment, fulfill
        assert _after_payment(order).endswith(f"/ad/{b['token']}?paid=1")
        assert fulfill(order["stripe_session_id"], "product_ad", None, b["token"]).endswith("?paid=1")
    finally:
        config.ADS_PRICE_CENTS = 0
    # delete
    d = _planned("Delete Co", "delete.example")
    r = c.post(f"/ad/{d['token']}/delete")
    assert r.status_code == 200 and db.q1("SELECT stage FROM ad_brands WHERE id=?", (d["id"],))["stage"] == "optout"
    assert "Your preview is deleted and you won't get more emails from us." in r.text
    c.post(f"/ad/{b['token']}/delete")
    assert db.q1("SELECT stage FROM ad_brands WHERE id=?", (b["id"],))["stage"] == "paid", "a buyer's files stay"
    # a change request that stays open reminds Nikko once, a day later
    db.ex("UPDATE ad_requests SET status='new' WHERE brand_id=?", (b["id"],))
    assert adspec.remind_requests() == 0
    db.ex("UPDATE ad_requests SET created_at=? WHERE brand_id=?", (db.iso(db.now() - adspec.timedelta(days=2)), b["id"]))
    assert adspec.remind_requests() == 1 and adspec.remind_requests() == 0
    assert emailer.is_dnc("hi@delete.example") and emailer.is_dnc(None, "ad:delete.example")
    assert c.get(f"/ad/{d['token']}").status_code == 410
    # admin
    assert c.get("/admin/ads").status_code == 401
    r = c.get("/admin/ads", auth=AUTH)
    assert r.status_code == 200 and "Page Co" in r.text and "Use the blue one please" in r.text
    plan = c.get(f"/admin/ads/{b['id']}/plan.json", auth=AUTH).json()
    assert plan["scenes"][0]["text"] == "BioCollagen Melt Mask"
    assert "1 new store" in c.post("/admin/ads/import", data={"hosts": "newshop.example"}, auth=AUTH).text
    print("ad page + checkout OK")


def test_emails_gated_and_replies():
    db.init()
    b = _planned("Mail Co", "mail.example")
    db.update("ad_brands", b["id"], {"video_key": emailshots.key_for(b["token"], "ad1"), "stage": "rendered",
                                     "rendered_at": db.iso()})
    assert "skipped" in adspec.send_due(), "emails stay off until the wording is approved"
    config.ADS_SEND = True
    orig_hours = local.in_local_send_hours
    local.in_local_send_hours = lambda city: True
    try:
        db.ex("UPDATE ad_brands SET stage='skipped' WHERE id!=?", (b["id"],))
        res = adspec.send_due()
        assert res["sent"] == 1, res
        e = db.q1("SELECT * FROM emails WHERE ad_brand_id=?", (b["id"],))
        assert e["subject"] == "Mail Co's new ad" and e["message_id"].endswith("@websites.reelkix.com>")
        row = db.q1("SELECT * FROM ad_brands WHERE id=?", (b["id"],))
        assert row["stage"] == "contacted" and row["emails_sent"] == 1 and row["expires_at"]
        # no moving picture was made: none is announced
        assert "preview:" not in json.dumps(adspec.ad_email(row, 0)[1]) and "moving:" not in json.dumps(adspec.ad_email(row, 1)[1])
        db.insert("shot_files", {"path": f"/i/{row['video_key']}.gif", "hash": "h", "ad_brand_id": b["id"], "created_at": db.iso()})
        assert "Here it is moving:" in json.dumps(adspec.ad_email(row, 1)[1])
        subject, blocks = adspec.ad_email(row, 0)
        body = json.dumps(blocks)
        assert "15-second ad for your BioCollagen Melt Mask" in body and "$" not in body, "no price in email 1"
        assert "Would you rather use your own video?" in body
        config.ADS_PRICE_CENTS = 9900
        two = json.dumps(adspec.ad_email(row, 1)[1])
        config.ADS_PRICE_CENTS = 0
        assert "It's yours for $99, one time: the 15-second ad, ready to post or run as an ad." in two
        assert "square" not in two and "Reply with any change you'd like and I'll make it first." in two
        assert any(b_[0] == "img" and b_[1].endswith(".gif") for b_ in blocks)
        # follow-up = a reply in the same thread
        db.ex("UPDATE ad_brands SET last_emailed_at=? WHERE id=?", (db.iso(db.now() - adspec.timedelta(days=4)), b["id"]))
        assert adspec.send_due()["followups"] == 1
        f = db.q("SELECT * FROM emails WHERE ad_brand_id=? ORDER BY id", (b["id"],))[-1]
        assert f["subject"] == "Re: Mail Co's new ad"
        # a reply to it becomes a change request and stops the emails
        from email.message import EmailMessage
        m = EmailMessage()
        m["From"], m["Subject"], m["In-Reply-To"] = "hi@mail.example", "Re: Mail Co's new ad", e["message_id"]
        m["Message-ID"] = "<r1@mail.example>"
        m.set_content("Love it! Can you use the pink one?\n\nOn Mon someone wrote:\n> old")
        assert replies.handle(m) == "change"
        rq = db.q1("SELECT * FROM ad_requests WHERE brand_id=? AND source='reply'", (b["id"],))
        assert rq["message"] == "Love it! Can you use the pink one?"
        db.ex("UPDATE ad_brands SET last_emailed_at=? WHERE id=?", (db.iso(db.now() - adspec.timedelta(days=4)), b["id"]))
        assert adspec.send_due()["followups"] == 0, "a reply stops the sequence"
        m2 = EmailMessage()
        m2["From"], m2["Subject"], m2["In-Reply-To"] = "hi@mail.example", "Re: x", e["message_id"]
        m2.set_content("No thanks")
        assert replies.handle(m2) == "optout" and emailer.is_dnc("hi@mail.example")
    finally:
        config.ADS_SEND = False
        local.in_local_send_hours = orig_hours
    # take-down day passes -> expired
    db.ex("UPDATE ad_brands SET stage='contacted', expires_at=? WHERE id=?", (db.iso(db.now() - adspec.timedelta(days=1)),
                                                                              b["id"]))
    assert adspec.expire()["expired"] == 1
    assert db.q1("SELECT stage FROM ad_brands WHERE id=?", (b["id"],))["stage"] == "expired"
    print("emails + replies OK")


def test_hand_made_uploads():
    """Ads made on the PC (2026-12-20): only released videos come in, the next pass hosts them, the price in the ad is
    read again before email 1, and no "last note" goes out between Christmas and New Year's Day."""
    db.init()
    c = TestClient(app)
    b = _planned("Hand Co", "hand.example")
    vid, gif, jpg = b"V" * 20_000, b"G" * 5_000, b"J" * 5_000
    files = {"ad": ("ad.mp4", vid), "poster": ("p.jpg", jpg), "preview": ("p.gif", gif)}
    form = {"music": "Track | licence", "price_cents": "3500", "variant": "Taffy (6 bags)"}
    url = f"/api/ads/{b['id']}/finished"
    assert c.post(url, files=files, data=form).status_code == 401, "the PC's key only"
    config.VIDEO_WORKER_KEY = "k"
    orig_rel = adspec.RELEASED_FILE
    adspec.RELEASED_FILE = Path(TMP) / "ads_released.json"
    orig_deploy = emailshots.deploy
    try:
        h = {"X-Worker-Key": "k"}
        r = c.post(url, files=files, data=form, headers=h)
        assert r.status_code == 400 and "released list" in r.json()["error"], "no list = nothing comes in"
        adspec.RELEASED_FILE.write_text(json.dumps([hashlib.sha256(vid).hexdigest()]))
        assert "price" in c.post(url, files=files, data={**form, "price_cents": "0"}, headers=h).json()["error"]
        r = c.post(url, files=files, data=form, headers=h)
        assert r.json() == {"ok": True, "has_email": True, "stage": "planned"}, r.text
        assert adspec.publish_uploads() == {"skipped": "Cloudflare secrets missing", "waiting": 1}
        sent = {}
        emailshots.deploy = lambda f: sent.update(f)
        config.CLOUDFLARE_API_TOKEN, config.CLOUDFLARE_ACCOUNT_ID = "t", "a"
        assert adspec.publish_uploads() == {"hosted": 1, "waiting": 0}
        assert sorted(sent.values()) == sorted([vid, gif, jpg]) and adspec.publish_uploads() == {"waiting": 0}
        row = db.q1("SELECT * FROM ad_brands WHERE id=?", (b["id"],))
        assert row["stage"] == "rendered" and row["video_key"] and not db.get_blob(f"ad/{b['id']}/ad.mp4")
        assert json.loads(row["plan_json"])["music"]["used"] == "Track | licence"
        # price read again on their store
        p = json.loads(row["product_json"])
        js = p["url"] + ".js"
        orig_raw = adspec._Reader._raw
        def store(variants):
            adspec._Reader._raw = fake_web({js: {"variants": variants}})
        try:
            store([{"title": "Taffy (6 bags)", "price": 3500, "available": True}])
            assert adspec.price_still(row) is None
            store([{"title": "Taffy (6 bags)", "price": 3900, "available": True}])
            assert "no longer on their store" in adspec.price_still(row)
            store([{"title": "Taffy (6 bags)", "price": 3500, "available": False}])
            assert "sold out" in adspec.price_still(row)
            store([{"title": "Other", "price": 3500, "available": True}])
            assert "option shown" in adspec.price_still(row)
            config.ADS_SEND = True
            orig_hours = local.in_local_send_hours
            local.in_local_send_hours = lambda city: True
            try:
                db.ex("UPDATE ad_brands SET stage='skipped' WHERE id!=? AND stage='rendered'", (b["id"],))
                res = adspec.send_due()
                assert res["sent"] == 0 and res["held_price"] == 1, res
                assert "price check" in db.q1("SELECT render_error FROM ad_brands WHERE id=?", (b["id"],))["render_error"]
                store([{"title": "Taffy (6 bags)", "price": 3500, "available": True}])
                assert adspec.send_due()["sent"] == 1
                row = db.q1("SELECT * FROM ad_brands WHERE id=?", (b["id"],))
                days = (db.parse_iso(row["expires_at"]) - db.now()).days
                assert days in (13, 14), "taken down 14 days after email 1"
                # Christmas week: email 2 goes, the last note waits
                db.ex("UPDATE ad_brands SET emails_sent=2, last_emailed_at=? WHERE id=?",
                      (db.iso(db.now() - adspec.timedelta(days=4)), b["id"]))
                real_now = db.now
                from datetime import datetime, timezone
                db.now = lambda: datetime(2026, 12, 27, 15, tzinfo=timezone.utc)
                try:
                    db.ex("UPDATE ad_brands SET last_emailed_at=?, expires_at=? WHERE id=?",
                          ("2026-12-20T00:00:00+00:00", "2027-01-10T00:00:00+00:00", b["id"]))
                    res = adspec.send_due()
                    assert res["followups"] == 0 and res["held_holiday"] == 1, res
                    db.now = lambda: datetime(2026, 12, 24, 15, tzinfo=timezone.utc)
                    db.ex("UPDATE ad_brands SET emails_sent=1 WHERE id=?", (b["id"],))
                    assert adspec.send_due()["followups"] == 0, "nothing goes out on Dec 24 and 25"
                    db.ex("UPDATE ad_brands SET emails_sent=2 WHERE id=?", (b["id"],))
                    db.now = lambda: datetime(2027, 1, 2, 15, tzinfo=timezone.utc)
                    assert adspec.send_due()["followups"] == 1
                finally:
                    db.now = real_now
            finally:
                config.ADS_SEND = False
                local.in_local_send_hours = orig_hours
        finally:
            adspec._Reader._raw = orig_raw
        # its own offer (the first photo ads: $49.50); the setting is the price for the rest
        config.ADS_PRICE_CENTS = 9900
        try:
            db.update("ad_brands", b["id"], {"plan_json": json.dumps({**json.loads(row["plan_json"]), "offer_cents": 4950})})
            r2 = db.q1("SELECT * FROM ad_brands WHERE id=?", (b["id"],))
            assert adspec.price_cents(r2) == 4950 and "$49.50" in json.dumps(adspec.ad_email(r2, 1)[1])
            assert "Get my ad · $49.50" in c.get(f"/ad/{row['token']}?staff=1").text
            db.update("ad_brands", b["id"], {"plan_json": row["plan_json"]})
            assert adspec.price_cents(row) == 9900
        finally:
            config.ADS_PRICE_CENTS = 0
        # after email 1 a new video only for a change the store asked for; the buy button waits meanwhile
        assert "no change asked for" in c.post(url, files=files, data=form, headers=h).json()["error"]
        config.ADS_PRICE_CENTS = 9900
        try:
            assert "Get my ad" in c.get(f"/ad/{row['token']}?staff=1").text
            adspec.add_request(row, "page", "Use the pink one")
            assert "Get my ad" not in c.get(f"/ad/{row['token']}?staff=1").text, "no buying the old ad"
            assert c.post(f"/ad/{row['token']}/buy").status_code == 400
            assert c.post(url, files=files, data=form, headers=h).json()["ok"]
            db.ex("UPDATE ad_brands SET expires_at=? WHERE id=?", (db.iso(db.now() + adspec.timedelta(days=1)), b["id"]))
            sent.clear()
            assert adspec.publish_uploads() == {"hosted": 1, "waiting": 0} and sent
            row2 = db.q1("SELECT * FROM ad_brands WHERE id=?", (b["id"],))
            assert row2["video_key"] != row["video_key"], "a changed ad gets new file names"
            assert row2["stage"] == "contacted" and (db.parse_iso(row2["expires_at"]) - db.now()).days >= 6
            assert not adspec.open_change(row2) and "Get my ad" in c.get(f"/ad/{row['token']}?staff=1").text
            # checkout can't outlive the preview
            db.ex("UPDATE ad_brands SET expires_at=? WHERE id=?", (db.iso(db.now() + adspec.timedelta(minutes=20)), b["id"]))
            assert c.post(f"/ad/{row['token']}/buy").status_code == 400
        finally:
            config.ADS_PRICE_CENTS = 0
        r = c.get(f"/ad/{row['token']}?staff=1")
        assert "v.muted=false" in r.text, "Sound on: tap the video"
    finally:
        config.VIDEO_WORKER_KEY = ""
        adspec.RELEASED_FILE = orig_rel
        emailshots.deploy = orig_deploy
        config.CLOUDFLARE_API_TOKEN, config.CLOUDFLARE_ACCOUNT_ID = "", ""
    print("hand-made uploads OK")


if __name__ == "__main__":
    test_words_and_plan()
    test_targeting()
    test_discovery()
    test_read_store()
    test_find_task_public_logs()
    test_render_slot()
    test_ad_page_and_checkout()
    test_emails_gated_and_replies()
    test_hand_made_uploads()
    print("ADS PASSED", "postgres" if db.is_pg() else "sqlite", TMP)
