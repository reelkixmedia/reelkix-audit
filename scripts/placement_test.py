"""Inbox or spam? One real website email from each sending address, ONLY to PLACEMENT_TO (Nikko's own inbox). Same code,
wording, headers and footer as the emails businesses get; two made-up businesses, so the preview link opens "not found".
Uses an empty throwaway database: nothing is counted or scheduled. Prints no address. Started by hand only: test emails
go out on Mondays, or when Nikko says yes."""
import os
import sys
import tempfile
import time

os.environ["DATABASE_URL"] = ""
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="placement_")
from creator_audit import config, db, emailer, local  # noqa: E402

to = os.environ["TO"]
assert config.WORDING_GATE and not config.DATABASE_URL
db.init()
zoho = {"host": config.ZOHO_SMTP_HOST, "port": 587, "user": config.ZOHO_ADDR, "password": config.ZOHO_APP_PASSWORD, "via": "zoho"}
senders = [("getreelkix.com (Zoho)", config.ZOHO_ADDR, zoho), ("notify.reelkix.com (Resend)", config.PITCH_RESEND_ADDR, None)]
bad = 0
for i, (label, addr, smtp) in enumerate(senders):
    name = ("Harbor Oak Lawn Care", "Cedar Point Lawn Care")[i]
    b = {"id": 4, "token": db.token(16), "category": "landscaping", "city": "Springfield MO", "email_round": 1, "shot_key": None}
    subject, html, text = local._business_email(b, {"name": name, "type": "landscaper"}, {"site": None}, 0)
    if i:
        time.sleep(0 if not config.SMTP_HOST else 60)
    try:
        emailer.send("outreach", to, subject, html, text, channel_id=f"place:test{i}", business=True,
                     from_addr=f"{config.PITCH_FROM_NAME} <{addr}>", smtp=smtp if config.SMTP_HOST else None,
                     reply_to=local.pitch_reply_to(smtp), msgid_domain=config.PITCH_MSGID_DOMAIN)
        print("sent from", label, "| subject:", subject)
    except Exception as e:  # noqa: BLE001  the type only: a message could hold an address
        bad += 1
        print("NOT sent from", label, "|", type(e).__name__)
sys.exit(bool(bad))
