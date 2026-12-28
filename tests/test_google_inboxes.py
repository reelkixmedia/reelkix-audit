"""2026-12-28: Google inboxes get website emails only from the Resend address, everybody else from Zoho (Gmail puts the
Zoho address in spam). python -m pytest tests/test_google_inboxes.py"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="google_test_"), "WORDING_GATE": "false", "STRIPE_SECRET_KEY": "",
                   "SMTP_HOST": "", "EMAIL_DOMAIN_CHECK": "false", "CHECK_SERVER": "false", "BASE_URL": "http://testserver"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from creator_audit import config, db, emailer, local, mailcheck  # noqa: E402

MX = {"shop.test": ["1 aspmx.l.google.com.", "5 alt1.aspmx.l.google.com."], "new.test": ["1 smtp.google.com."],
      "ms.test": ["0 ms-test.mail.protection.outlook.com."], "fake.test": ["1 google.com.evil.test."], "none.test": []}


def _ask(resolver, name, rtype):
    return None if name == "down.test" else (0, MX.get(name, []))


def test_who_is_google():
    with mock.patch.object(config, "EMAIL_DOMAIN_CHECK", True), mock.patch.object(mailcheck, "_ask", side_effect=_ask):
        mailcheck._google.clear()
        assert [e for e in ("a@gmail.com", "B@Shop.test", "a@new.test", "a@ms.test", "a@fake.test", "a@none.test", "a@down.test",
                            "a@yahoo.com", "a@outlook.com", "", None) if mailcheck.google(e)] == ["a@gmail.com", "B@Shop.test", "a@new.test"]
        assert "down.test" not in mailcheck._google       # asked again next time
        mailcheck._google.clear()


def test_sender_per_address():
    resend = ("Nikko at Reelkix <nikko@notify.reelkix.com>", None)
    assert local.pitch_sender("a@yahoo.com") == resend == local.pitch_sender("a@gmail.com")   # no Zoho: Resend only
    with mock.patch.object(config, "ZOHO_APP_PASSWORD", "x"):
        assert local.pitch_sender("a@gmail.com", (5, 5)) == resend
        assert local.pitch_sender("a@yahoo.com", (5, 5))[1]["via"] == "zoho"
        assert local.pitch_sender("a@gmail.com", (5, 0)) is None and local.pitch_sender("a@yahoo.com", (0, 5)) is None
        with mock.patch.object(config, "PITCH_GOOGLE_VIA_RESEND", False), mock.patch.object(local, "pitch_caps", return_value=(1, 0)), \
                mock.patch.object(local, "_zoho_sent_today", return_value=0), mock.patch.object(local, "_resend_pitches_today", return_value=0):
            assert local.pitch_sender("a@gmail.com")[1]["via"] == "zoho"                       # switched off: as before


def test_send_loop():
    """Each mailbox only its own addresses, both shares used, nobody lost: the rest wait."""
    db.init()
    for i in range(12):
        db.ex("INSERT INTO businesses (place_id, token, category, city, stage, kind, site_url, site_json, contact_email, approved_at, "
              "created_at, updated_at, emails_sent, copy_reviewed, expires_at) VALUES (?,?,?,?,'approved','redesign','https://x.test','{}',?,?,?,?,0,1,?)",
              (f"p{i}", f"t{i}", "roofing", "Tampa FL", f"a{i}@{'gmail.com' if i < 6 else 'yahoo.com'}", db.iso(), db.iso(), db.iso(),
               db.iso(db.now() + local.timedelta(days=20))))
    went = []

    def send(kind, to, subject, html, text, **kw):
        went.append((to.split("@")[1], (kw["smtp"] or {}).get("via", "resend")))
        return db.q1("SELECT 1 n")["n"]
    used = lambda via: sum(1 for w in went if w[1] == via)  # noqa: E731
    with mock.patch.object(config, "ZOHO_APP_PASSWORD", "x"), mock.patch.object(config, "PITCH_PAUSE_S", (0, 0)), \
            mock.patch.object(config, "PITCH_MAX_PER_PASS", 0), mock.patch.object(local, "pitch_caps", return_value=(4, 2)), \
            mock.patch.object(local, "_zoho_sent_today", side_effect=lambda: used("zoho")), \
            mock.patch.object(local, "_resend_pitches_today", side_effect=lambda: used("resend")), \
            mock.patch.object(local, "in_local_send_hours", return_value=True), mock.patch.object(local, "_picture_first", return_value=False), \
            mock.patch.object(emailer, "block_dead_domain", return_value=False), mock.patch.object(emailer, "send", side_effect=send), \
            mock.patch.object(local, "_email_details", return_value=({"name": "Shop", "status": "OPERATIONAL"}, False)) as looks, \
            mock.patch.object(local, "preview_context", return_value={"site": {}}), \
            mock.patch.object(local, "_business_email", return_value=("s", "<p>x</p>", "x")):
        res = local.send_emails()
    assert sorted(went) == [("gmail.com", "resend")] * 2 + [("yahoo.com", "zoho")] * 4, (went, res)
    assert res["sent"] == 6 and looks.call_count == 6, res            # nobody who has to wait costs a Google look
    assert db.q1("SELECT COUNT(*) n FROM businesses WHERE emails_sent=0")["n"] == 6
