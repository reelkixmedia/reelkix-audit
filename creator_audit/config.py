"""All settings come from environment variables (or a .env file next to the project).

Anything left blank falls back to a safe local/dev behaviour:
  - no STRIPE_SECRET_KEY      -> "dev checkout" that marks orders paid instantly
  - no ANTHROPIC_API_KEY      -> deterministic template writer (still number-checked)
  - YOUTUBE_API_KEY=fake      -> synthetic YouTube data for local testing
  - no SMTP_HOST              -> emails are written to data/outbox/*.eml
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _s(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _i(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _b(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in _s(name, default).split(",") if x.strip()]


# ---------- paths ----------
DATA_DIR = Path(_s("DATA_DIR", str(ROOT / "data")))
DB_PATH = DATA_DIR / "audit.db"
# Postgres connection string (Neon free tier). Blank = SQLite file in DATA_DIR (local dev + tests).
DATABASE_URL = _s("DATABASE_URL")
UPLOAD_DIR = DATA_DIR / "uploads"
REPORT_DIR = DATA_DIR / "reports"
OUTBOX_DIR = DATA_DIR / "outbox"
VIDEO_DIR = DATA_DIR / "videos"
for _d in (DATA_DIR, UPLOAD_DIR, REPORT_DIR, OUTBOX_DIR, VIDEO_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---------- site ----------
BASE_URL = _s("BASE_URL", "http://localhost:8000").rstrip("/")
SITE_URL = _s("SITE_URL", "https://reelkix.com").rstrip("/")  # main Reelkix site (header/footer links)
# Free hosting sleeps when idle. With WAKE_LINKS on, links we email go through reelkix.com/go/#<path>, a static
# Netlify page that waits for this server to wake up and then forwards. Off locally and in tests.
WAKE_LINKS = _b("WAKE_LINKS", False)
# website emails wait while the server behind their links does not answer (its free hours can run out in a month)
CHECK_SERVER = _b("CHECK_SERVER", False)


def link(path: str) -> str:
    """Public URL for a page on this server, for emails and redirects that leave the site."""
    return f"{BASE_URL}/go/#{path}" if WAKE_LINKS else f"{BASE_URL}{path}"
PRODUCT_NAME = _s("PRODUCT_NAME", "Creator Audit")  # open decision in the spec
BRAND = _s("BRAND", "Reelkix")
BUSINESS_ADDRESS = _s("BUSINESS_ADDRESS", "Reelkix, 123 Example St, Tampa, FL 33602, USA")
SUPPORT_EMAIL = _s("SUPPORT_EMAIL", "hello@reelkix.com")
ADMIN_EMAIL = _s("ADMIN_EMAIL", "")  # weekly summary + flagged-job alerts
ADMIN_USER = _s("ADMIN_USER", "admin")
ADMIN_PASSWORD = _s("ADMIN_PASSWORD", "change-me")
VIDEO_WORKER_KEY = _s("VIDEO_WORKER_KEY", "")  # shared secret for the mascot render worker
# Premium video walkthrough (video.py): rendered by the GitHub Action, promised within 2 days
VIDEO_MASCOT = _s("VIDEO_MASCOT", "koala")     # clips in creator_audit/video_assets/<mascot>_{talk,point,present}.mp4
VIDEO_HOST_NAME = _s("VIDEO_HOST_NAME", "")   # what the host calls herself ("Hi, I'm ..."); blank = no name
VIDEO_VOICE = _s("VIDEO_VOICE", "af_heart")   # Kokoro voice (af_heart = the female voice approved for Ms. Ola)
VIDEO_SPEED = _f("VIDEO_SPEED", 1.0)
VIDEO_PROMISE_DAYS = _i("VIDEO_PROMISE_DAYS", 2)
VIDEO_ALERT_HOURS = _i("VIDEO_ALERT_HOURS", 36)
VIDEO_TEASERS = _b("VIDEO_TEASERS", False)  # mascot clips for free teasers too (off: Premium only)

# ---------- pricing (cents) ----------
PRICE_STANDARD = _i("PRICE_STANDARD_CENTS", 1999)
PRICE_PREMIUM = _i("PRICE_PREMIUM_CENTS", 4900)  # $49, decided 2026-11-16
PREMIUM_ENABLED = _b("PREMIUM_ENABLED", True)  # false = not sold or upsold
PRICE_UNLOCK = _i("PRICE_UNLOCK_CENTS", 499)
UNLOCK_ENABLED = _b("UNLOCK_ENABLED", True)

# ---------- stripe ----------
STRIPE_SECRET_KEY = _s("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = _s("STRIPE_WEBHOOK_SECRET")
# Resend webhook (email.bounced / email.complained) signing secret, "whsec_...": hard bounces and spam
# complaints go on the do-not-contact list so no follow-up ever goes to them again
RESEND_WEBHOOK_SECRET = _s("RESEND_WEBHOOK_SECRET")
# 2026-12-13: every pass also reads Resend's sent-email list (resend_events.py) with RESEND_READ_API_KEY (full access;
# the SMTP key is sending-only) and puts bounced / spam-marked / suppressed addresses on do-not-contact. The first
# good read looks back this many days, later ones the shorter window.
RESEND_EVENTS_BACKFILL_DAYS = _i("RESEND_EVENTS_BACKFILL_DAYS", 45)
RESEND_EVENTS_DAYS = _i("RESEND_EVENTS_DAYS", 14)
# Dev checkout (orders marked paid with no payment) is only allowed locally, never with a production database.
DEV_CHECKOUT = not STRIPE_SECRET_KEY and _b("ALLOW_DEV_CHECKOUT", not DATABASE_URL)
STRIPE_APP_TAG = "reelkix-audit"  # metadata.app on our Checkout Sessions; the shared Stripe account sells other things too

# ---------- claude ----------
ANTHROPIC_API_KEY = _s("ANTHROPIC_API_KEY")
CLAUDE_MODEL = _s("CLAUDE_MODEL", "claude-opus-5-5")
CLAUDE_EFFORT = _s("CLAUDE_EFFORT", "medium")
# Which tiers use Claude when ANTHROPIC_API_KEY is set (e.g. "premium" = only $49 orders, so cost only on those sales)
CLAUDE_TIERS = _list("CLAUDE_TIERS", "teaser,unlock,standard,premium")
PROMPT_VERSION = "p1.0"
REPORT_VERSION = "r1.0"

# ---------- youtube ----------
YOUTUBE_API_KEY = _s("YOUTUBE_API_KEY")
SHORTS_MAX_SECONDS = _i("SHORTS_MAX_SECONDS", 180)
MAX_VIDEOS_PULLED = _i("MAX_VIDEOS_PULLED", 200)

# ---------- scoring ----------
WEIGHTS = {
    "consistency": _f("W_CONSISTENCY", 20),
    "momentum": _f("W_MOMENTUM", 20),
    "packaging": _f("W_PACKAGING", 20),
    "retention": _f("W_RETENTION", 20),
    "conversion": _f("W_CONVERSION", 20),
}
TARGET_UPLOADS_PER_WEEK = _f("TARGET_UPLOADS_PER_WEEK", 2.0)

# ---------- email ----------
SMTP_HOST = _s("SMTP_HOST")
SMTP_PORT = _i("SMTP_PORT", 587)
SMTP_USER = _s("SMTP_USER")
SMTP_PASSWORD = _s("SMTP_PASSWORD")
SMTP_TLS = _b("SMTP_TLS", True)
# No SMTP: emails are written to data/outbox (local only). With a production database they are refused instead,
# so nobody is marked "emailed" when nothing went out.
OUTBOX_ALLOWED = _b("ALLOW_OUTBOX", not DATABASE_URL)
MAIL_FROM = _s("MAIL_FROM", f"{BRAND} Audits <audits@reelkix.com>")
OUTREACH_FROM = _s("OUTREACH_FROM", MAIL_FROM)

# ---------- outreach ----------
OUTREACH_NICHES = _list("OUTREACH_NICHES", "fitness,cooking,gaming")
OUTREACH_MIN_SUBS = _i("OUTREACH_MIN_SUBS", 1_000)
OUTREACH_MAX_SUBS = _i("OUTREACH_MAX_SUBS", 100_000)
OUTREACH_ACTIVE_DAYS = _i("OUTREACH_ACTIVE_DAYS", 30)
OUTREACH_DECLINE_RATIO = _f("OUTREACH_DECLINE_RATIO", 0.8)  # recent median < 80% of earlier median
OUTREACH_SEARCHES_PER_DAY = _i("OUTREACH_SEARCHES_PER_DAY", 60)  # quota: 100 search calls/day
OUTREACH_RESULTS_PER_SEARCH = _i("OUTREACH_RESULTS_PER_SEARCH", 25)
# Spec: contacts are reviewed by hand before sending. Set true to let contacts that
# arrive from a trusted lead-source import skip the review queue.
OUTREACH_AUTO_APPROVE_IMPORTS = _b("OUTREACH_AUTO_APPROVE_IMPORTS", False)
# Creator emails found automatically (channel description or their own site) are approved and sent (2026-12-05)
CREATOR_AUTO_APPROVE = _b("CREATOR_AUTO_APPROVE", True)
CREATOR_BACKFILL_PER_PASS = _i("CREATOR_BACKFILL_PER_PASS", 500)
CREATOR_BACKFILL_SECONDS = _i("CREATOR_BACKFILL_SECONDS", 900)
OUTREACH_MAX_TEASER_AGE_DAYS = _i("OUTREACH_MAX_TEASER_AGE_DAYS", 14)  # older audit numbers are too stale to quote
OUTREACH_DAILY_SEND_LIMIT = _i("OUTREACH_DAILY_SEND_LIMIT", 40)
# 2026-12-14 (Nikko: "Yes, fix it"): creator emails used 60 of the 70 shared sends in one morning pass, so no
# website first email went out. On weekdays before OUTREACH_WEBSITE_HOLD_UNTIL (US Eastern hour; 14 = 11 a.m.
# Pacific, when the last website send window closes) up to this many of the day's sends wait for website emails.
OUTREACH_WEBSITE_RESERVE = _i("OUTREACH_WEBSITE_RESERVE", 25)
# 2026-12-14 (Nikko): creator emails and website follow-ups have produced nothing, so they are the fewest emails:
# creator emails (first + follow-ups) at most this many a day; website follow-ups go after first emails, at most
# LOCAL_FOLLOWUP_DAILY a day (preview visitors' one note still goes first).
OUTREACH_CREATOR_DAILY = _i("OUTREACH_CREATOR_DAILY", 10)
# 2026-12-16 (Nikko: creator audits and podcast clips on hold for the rental, realtor, builder and website engines).
# Off = no scan, no emails (first or follow-up), no new samples. Reports, clip pages, opt-outs and orders keep working.
CREATOR_LANE_ON = _b("CREATOR_LANE_ON", False)
CLIP_LANE_ON = _b("CLIP_LANE_ON", False)
LOCAL_FOLLOWUP_DAILY = _i("LOCAL_FOLLOWUP_DAILY", 15)  # 5 -> 15 on 2026-12-16, taking turns with first emails (local.mix)
OUTREACH_WEBSITE_HOLD_UNTIL = _i("OUTREACH_WEBSITE_HOLD_UNTIL", 14)
# Local-business pitches: random pause between sends and a cap per pass (set in cron.yml; 0 = off, so admin clicks don't hang)
PITCH_PAUSE_S = (_i("PITCH_PAUSE_MIN_S", 0), _i("PITCH_PAUSE_MAX_S", 0))
PITCH_MAX_PER_PASS = _i("PITCH_MAX_PER_PASS", 0)
OUTREACH_FOLLOWUP_DAYS = _i("OUTREACH_FOLLOWUP_DAYS", 4)
OUTREACH_MAX_FOLLOWUPS = _i("OUTREACH_MAX_FOLLOWUPS", 2)  # creators first emailed before LOCAL_SEQUENCE_V2_FROM keep 1
OUTREACH_SEND_HOURS = (_i("OUTREACH_SEND_START_HOUR", 9), _i("OUTREACH_SEND_END_HOUR", 17))
# Local-business pitches (reports/Cold email reply tactics.md): replies peak ~7 a.m. local; 3 emails over ~8 days
# Nikko 2026-12-22: no emails to businesses on these days (their own local date); everything waits and goes out after
NO_PITCH_DAYS = {"2026-12-24", "2026-12-25"}
LOCAL_SEND_HOURS = (_i("LOCAL_SEND_START_HOUR", 7), _i("LOCAL_SEND_END_HOUR", 11))
LOCAL_MAX_FOLLOWUPS = _i("LOCAL_MAX_FOLLOWUPS", 2)
LOCAL_FOLLOWUP_DAYS = _i("LOCAL_FOLLOWUP_DAYS", 4)
LOCAL_SEQUENCE_V2_FROM = _s("LOCAL_SEQUENCE_V2_FROM", "2026-12-06")  # first emailed before this: 1 follow-up max
TEASER_EXPIRY_DAYS = _i("TEASER_EXPIRY_DAYS", 30)

# ---------- podcast clip outreach (clips.py, /admin/clips) ----------
CLIP_FROM = _s("CLIP_FROM", f"Nikko at {BRAND} <nikko@notify.reelkix.com>")
CLIP_REPLY_TO = _s("CLIP_REPLY_TO", "")  # where "yes" replies land; blank = emailer.reply_inbox()
CLIP_DAILY_LIMIT = _i("CLIP_DAILY_LIMIT", 20)  # first emails + follow-ups per day (Resend free: 100/day shared)
CLIP_FOLLOWUP_DAYS = tuple(int(x) for x in _list("CLIP_FOLLOWUP_DAYS", "3,8"))  # days after the first email
CLIP_MAX_FOLLOWUPS = len(CLIP_FOLLOWUP_DAYS)
CLIP_SEND_TZ = _s("CLIP_SEND_TZ", "America/New_York")
CLIP_REVIEW_BACKLOG = _i("CLIP_REVIEW_BACKLOG", 8)  # the PC worker stops making samples while this many wait for review
# Nikko 2026-12-07: after ~27 hand approvals, sets the wording check passes clean go straight to "approved";
# anything flagged still waits in Review. false = every set waits for a person.
CLIP_AUTO_APPROVE = _b("CLIP_AUTO_APPROVE", True)
CLIP_APPROVED_BACKLOG = _i("CLIP_APPROVED_BACKLOG", 30)  # ...and the worker pauses while this many approved wait to send
# who gets sample clips: shows that already post Shorts do it themselves; tiny channels have nobody watching yet
CLIP_MAX_SHORTS = _i("CLIP_MAX_SHORTS", 2)          # recent Shorts on their channel; more = skipped
CLIP_MIN_SUBS = _i("CLIP_MIN_SUBS", 2000)           # YouTube shows below this are skipped (podcast-only shows still count)
CLIP_BEST_SUBS = (_i("CLIP_BEST_SUBS_MIN", 10000), _i("CLIP_BEST_SUBS_MAX", 150000))  # sampled first
CLIP_PAGE_HOSTS = _list("CLIP_PAGE_HOSTS", "reelkix-clips.netlify.app,clips.reelkix.com")
CLIP_OFFER = _s("CLIP_OFFER", "15 clips a month for $350, or you can try one week (4 clips) for $50")

# ---------- local business scanner ----------
GOOGLE_PLACES_API_KEY = _s("GOOGLE_PLACES_API_KEY")  # "fake" = synthetic offline businesses
# 2026-12-09 (Nikko: "expand who receives websites"): + higher-ticket home services, where one new job pays for
# the site many times over. Each has its own copy pack (copywriter.SUBTRADES). Medical stays out (parked by Nikko).
LOCAL_CATEGORIES = _list("LOCAL_CATEGORIES", "nail salon,barber shop,hair salon,auto repair,restaurant,bakery,plumber,"
                         "electrician,roofing contractor,painter,locksmith,landscaping,cleaning service,hvac contractor,"
                         "car wash,food truck,pest control,garage door repair,tree service,fence contractor,"
                         "concrete contractor,flooring contractor,remodeling contractor,pool service,moving company,"
                         "pressure washing service,junk removal,appliance repair,handyman,carpet cleaning")
# "US" = every larger city in all 50 states + DC (creator_audit/us_cities.py); or a comma list like "Tampa FL,Miami FL"
_cities = _s("LOCAL_CITIES", "US")
if _cities.strip().upper() == "US":
    from .us_cities import US as LOCAL_CITIES
else:
    LOCAL_CITIES = [x.strip() for x in _cities.split(",") if x.strip()]
# 25 searches x ~19 businesses = ~475 looked at a day (was 15). Text Search is the Enterprise SKU: ~1,000 free a month.
LOCAL_SEARCHES_PER_DAY = _i("LOCAL_SEARCHES_PER_DAY", 25)  # scan budget; self-serve lookups share the monthly cap below
# 2026-12-15: owners with no website from open data (leadpool.py). Up to POOL_SEARCHES of the searches above go to them
# (a category search finds ~0.2 reachable owners with no website). Small start: their addresses may be old.
POOL_SEARCHES = _i("POOL_SEARCHES", 20)
POOL_PILOT_DAILY = _i("POOL_PILOT_DAILY", 10)
POOL_PILOT_SIZE = _i("POOL_PILOT_SIZE", 60)
POOL_DAILY = _i("POOL_DAILY", 25)
POOL_MAX_BOUNCE = _f("POOL_MAX_BOUNCE", 0.05)
POOL_KEEP_DAYS = _i("POOL_KEEP_DAYS", 60)
# Hard monthly caps per Places SKU (Google's free allowance is ~1,000/month each for Text Search and Place
# Details Enterprise). Calls past the cap are refused, so the bill stays $0.
PLACES_MONTHLY_CAP_SEARCH = _i("PLACES_MONTHLY_CAP_SEARCH", 900)
PLACES_MONTHLY_CAP_DETAILS = _i("PLACES_MONTHLY_CAP_DETAILS", 900)
PLACES_MONTHLY_CAP_DETAILS_LITE = _i("PLACES_MONTHLY_CAP_DETAILS_LITE", 4500)  # name-level calls (Pro SKU, 5,000 free)
# 2026-12-13: the business's own Google photos on its preview, fetched when the page is viewed (never stored).
# Place Details Photos SKU: 1,000 free a month. 30 a day x 31 days = 930; past either cap, the page uses stock photos.
PLACES_MONTHLY_CAP_PHOTOS = _i("PLACES_MONTHLY_CAP_PHOTOS", 900)
PLACES_DAILY_CAP_PHOTOS = _i("PLACES_DAILY_CAP_PHOTOS", 30)
PREVIEW_GOOGLE_PHOTOS = _b("PREVIEW_GOOGLE_PHOTOS", True)
DETAILS_LOOK_RESERVE = _i("DETAILS_LOOK_RESERVE", 40)  # "no website on your listing" may go this deep for its fresh look
DETAILS_VISIT_RESERVE = _i("DETAILS_VISIT_RESERVE", 150)  # full calls kept for preview visits; emails use lite below it
# Established businesses only: a listing with this many Google reviews has real customers and money coming in
LOCAL_MIN_REVIEWS = _i("LOCAL_MIN_REVIEWS", 8)
# 2026-12-13: first emails go to these first: 4.7+ on Google with many reviews, in trades where a job is worth a lot
LOCAL_TOP_RATING = float(_s("LOCAL_TOP_RATING", "4.7"))
LOCAL_TOP_MIN_REVIEWS = _i("LOCAL_TOP_MIN_REVIEWS", 40)
# 2026-12-14 (Nikko): reach businesses that need help, not only the ones already doing great. New scans keep
# everyone rated LOCAL_MIN_RATING or higher (unrated ones too); from NEED_FIRST_FROM the first-email queue is
# most-in-need first (no website, then a broken one) and takes the rating bands in turn (local.queue_order), and the
# funnel report counts who buys by band.
LOCAL_MIN_RATING = _f("LOCAL_MIN_RATING", 2.5)
NEED_FIRST_FROM = _s("NEED_FIRST_FROM", "2026-12-15")
BIG_TICKET_WORDS = tuple(w.strip() for w in _s("BIG_TICKET_WORDS", "roof,hvac,heating,air condition,plumb,electric,"
                                                 "landscap,lawn care,remodel,renovat,restaurant").split(",") if w.strip())
LOCAL_TARGET = _s("LOCAL_TARGET", "no_website")  # no_website | no_website_or_weak
# Redesigns: businesses that HAVE a website get it read (sitecheck.py); weak ones get a redesigned preview,
# and the email they publish on their own site is used automatically (Nikko, 2026-11-23: "fully automatic").
REDESIGN_ENABLED = _b("REDESIGN_ENABLED", True)
REDESIGN_MAX_SCORE = _i("REDESIGN_MAX_SCORE", 85)  # below this = at least two real, fixable problems to point at
# 2026-12-09: every website a scan finds is read (was 60 of ~200: the rest were dropped unread), 8 at a time.
# The repo is public, so Actions minutes are free; the job's 60-minute limit is the real ceiling.
SITECHECKS_PER_SCAN = _i("SITECHECKS_PER_SCAN", 400)  # their own sites, read politely; free
SITECHECK_BUDGET_S = _i("SITECHECK_BUDGET_S", 1200)  # stop reading sites after 20 minutes per scan
SITECHECK_THREADS = _i("SITECHECK_THREADS", 8)  # sites read at once (each site is still read one page at a time)
REDESIGN_AUTO_SEND = _b("REDESIGN_AUTO_SEND", True)  # email found on their own site is approved for sending
# Contact finding (contactfind.py): a business is only built when a public email is found for it
# (their own site read deeper, then a free web search that must match their phone number). Nikko, 2026-12-02.
TAVILY_API_KEY = _s("TAVILY_API_KEY", "")  # free plan: 1,000 searches/month, no card
WEB_SEARCH_MONTHLY_CAP = _i("WEB_SEARCH_MONTHLY_CAP", 950)
CONTACT_LOOKUPS_PER_SCAN = _i("CONTACT_LOOKUPS_PER_SCAN", 60)  # web searches inside stop at WEB_SEARCH_MONTHLY_CAP
CONTACT_REQUIRED = _b("CONTACT_REQUIRED", True)  # false = build previews even with no way to reach them (old behaviour)
BACKFILL_PER_PASS = _i("BACKFILL_PER_PASS", 25)
BACKFILL_SEARCH_RESERVE = _i("BACKFILL_SEARCH_RESERVE", 400)  # web searches kept back for new scans each month
LOCAL_AUTO_SEND = _b("LOCAL_AUTO_SEND", True)  # false = scheduled passes send no local pitches or follow-ups (admin "Send now" still works)
LOCAL_SCAN_HOUR = _i("LOCAL_SCAN_HOUR", 2)  # 2 a.m. ET: the long scan runs at night, previews are ready for the morning sends
LOCAL_GATE = _s("LOCAL_GATE", "paywall")  # paywall ($ site) | consult (book-a-call button)
CONSULT_URL = _s("CONSULT_URL", "")
# Nikko 2026-12-08: $299 now includes their web address (a new .com bought for them, first year included, or their
# own connected) and our setup; businesses we email get $50 off (EMAIL_OFFER_CENTS), so $249 = the old price + the .com.
PRICE_WEBSITE = _i("PRICE_WEBSITE_CENTS", 29900)  # was $249 (2026-11-22) + a $49 .com add-on
# Done-for-you: we write the copy, pick photos, connect their domain and tidy their Google profile (about 3x DIY)
PRICE_WEBSITE_PRO = _i("PRICE_WEBSITE_PRO_CENTS", 74900)
WEBSITE_PRO_ENABLED = _b("WEBSITE_PRO_ENABLED", True)
WEBSITE_PRO_DAYS = _i("WEBSITE_PRO_DAYS", 3)  # business days promised for done-for-you delivery
WEBSITE_TERM_DAYS = _i("WEBSITE_TERM_DAYS", 365)  # Nikko 2026-12-14: the one-time price keeps the site online for a year
# Nikko 2026-12-14: half the first emails (odd business ids) say plainly what the price buys (a year online, your
# own .com, nothing technical to do, a 1-page plan) under a new subject; the funnel report compares the halves.
PITCH_AB = _b("PITCH_AB", True)
# Nikko 2026-12-15 ("Yes do the test"): half the first emails from PITCH_SHORT_FROM (business id // 4 odd, apart from
# the A/B and price-test halves) are the short plain email top cold emailers use: about 45 words, no picture, no
# price, one link, a yes/no question. Judged by preview visits per business emailed.
PITCH_SHORT_TEST = _b("PITCH_SHORT_TEST", True)
PITCH_SHORT_FROM = _s("PITCH_SHORT_FROM", "2026-12-15")
# 2026-12-16 (Nikko: people who don't click go to the back of the list and get another try): the day his new last-email
# line and comeback email were approved ("" = not yet). From then on a business that never opened its preview comes back
# once, LOCAL_COMEBACK_DAYS after our last email, a few a day. Anyone told "this is my last email" never does.
# Takes effect at the start of the NEXT day (UTC), so set it to the day it is published, or later, never earlier.
LOCAL_COMEBACK_FROM = _s("LOCAL_COMEBACK_FROM", "")
LOCAL_COMEBACK_DAYS = _i("LOCAL_COMEBACK_DAYS", 90)
# 2026-12-16: company addresses found next to a phone number on other sites bounced 5 times out of 14 (the rest: about
# 1 in 17), and bounces push every later email toward spam. They wait until there is a way to check them.
HOLD_RISKY_ADDRESSES = _b("HOLD_RISKY_ADDRESSES", True)
# 2026-12-16: messages he sends by hand (/admin/messages). Meta publishes no number for how many first messages are fine, only
# that very high frequencies are not, so it starts low: this many a day on each of Facebook, Instagram and TikTok.
SOCIAL_DAILY = _i("SOCIAL_DAILY", 10)
SOCIAL_SITES_PER_DAY = _i("SOCIAL_SITES_PER_DAY", 10)  # finished sites made from /admin/messages (one Google search each)
# A click this soon after our email is the company's mail filter trying the links, not a person (2026-12-22: two filters
# opened the page 5-8 s after the email and pressed "Get my website" 8 s later). 0 = count everything.
ROBOT_CLICK_S = _i("ROBOT_CLICK_S", 60)
SOCIAL_SITES_READY = _i("SOCIAL_SITES_READY", 10)  # website owners kept waiting with their site finished (social.prepare)
SOCIAL_KEEP_DAYS = _i("SOCIAL_KEEP_DAYS", 90)
# 2026-12-15 (Nikko: "Yes, add it"): cold emails skip addresses whose domain can't receive mail (mailcheck.py)
EMAIL_DOMAIN_CHECK = _b("EMAIL_DOMAIN_CHECK", True)
MOCK_EXPIRY_DAYS = _i("MOCK_EXPIRY_DAYS", 30)
DETAILS_CACHE_SECONDS = _i("DETAILS_CACHE_SECONDS", 3600)  # in-memory only; confirm vs Maps terms
LOCAL_AI_CHECK = _b("LOCAL_AI_CHECK", False)  # ask Claude (web search) whether AI names them; costs per check
# Paid sites are published as static pages to a separate free Netlify site (always fast, no sleeping server);
# reelkix.com proxies /s/* there. Without a token they are served by this app instead.
NETLIFY_AUTH_TOKEN = _s("NETLIFY_AUTH_TOKEN")
NETLIFY_SITES_ID = _s("NETLIFY_SITES_ID")
SITES_HOST = _s("SITES_HOST", "reelkix-sites.netlify.app")
# 2026-12-08: customer domains point at the reelkix.com Cloudflare Pages project (free, never sleeps); its
# functions/_middleware.js serves the right site for each customer host. Netlify's free credits ran out.
SITE_DOMAIN_HINT = _s("SITE_DOMAIN_HINT", "reelkix-sites.netlify.app")  # old Netlify target, no longer used
CUSTOM_DOMAIN_TARGET = _s("CUSTOM_DOMAIN_TARGET", "reelkix.pages.dev")  # CNAME target for customer domains
# Website engine fixes, 2026-12-08 (Nikko: everything automatic, no calls)
LOCAL_VISITOR_FOLLOWUP = _b("LOCAL_VISITOR_FOLLOWUP", True)  # one "how it goes live" email after a preview visit (Nikko OK 2026-12-08)
VISITOR_FOLLOWUP_HOURS = _i("VISITOR_FOLLOWUP_HOURS", 20)  # wait this long after the first visit
FREE_EDITS = _i("FREE_EDITS", 1)  # rounds of changes a website buyer makes themselves after launch (/site-edit/)
# Website assistant (assistant.py, Nikko 2026-12-09): chat button with FIXED answers on every preview and paid site,
# included with the website. Messages go to the owner's inbox. No AI (and no per-message cost) until the first sale.
ASSISTANT_ENABLED = _b("ASSISTANT_ENABLED", True)
ASSISTANT_REMIND_HOURS = _i("ASSISTANT_REMIND_HOURS", 4)  # one reminder if a message isn't marked handled by then
ASSISTANT_KEEP_DAYS = _i("ASSISTANT_KEEP_DAYS", 90)  # messages are deleted after this (the owner has them by email)
ASSISTANT_MAX_LEADS_PER_DAY = _i("ASSISTANT_MAX_LEADS_PER_DAY", 40)  # per site: a flood guard
DOMAIN_INCLUDED = _b("DOMAIN_INCLUDED", True)  # the price includes the web address: they pick new .com or their own on the setup form
# 2027-01-01 price test (Nikko approved 2026-12-14): businesses FIRST emailed from PRICE_TEST_FROM (just after the
# holiday price ends) are split in two by id (id // 2 % 2, so it doesn't line up with the wording A/B on id % 2):
# half are quoted PRICE_WEBSITE_HIGH, half PRICE_WEBSITE. The quote is stored on the business (businesses.price_cents)
# at its first email, so the emails, the preview page, the Q&A and the checkout always say the same number.
# Cancelled by Nikko 2026-12-22, before it began: reelkix.com now shows $299, so nobody may be quoted $399.
PRICE_TEST = _b("PRICE_TEST", False)
PRICE_TEST_FROM = _s("PRICE_TEST_FROM", "2027-01-01T08:00:00+00:00")
PRICE_WEBSITE_HIGH = _i("PRICE_WEBSITE_HIGH_CENTS", 39900)
EMAIL_OFFER_CENTS = _i("EMAIL_OFFER_CENTS", 5000)  # $50 off the DIY site for businesses we emailed (0 = off)
EMAIL_OFFER_DAYS = _i("EMAIL_OFFER_DAYS", 10)  # runs this long after the first email; every email states the real end day
# 2026-12-11 (Nikko approved the rewrite, reports/Cold email that shows the product.md): one real holiday date for
# everyone instead of a rolling "$50 off until Friday". $249 through Dec 31 (held until midnight in California),
# then $299. Businesses already told a later date keep it (an end date only ever moves later, never sooner).
HOLIDAY_ENDS = _s("HOLIDAY_ENDS", "2027-01-01T07:59:00+00:00")
# Website pitch sender (Nikko approved 2026-12-11): a person, not a brand. With ZOHO_APP_PASSWORD set, pitches go out
# from the Zoho mailbox (nikko@getreelkix.com; Resend's rules don't allow cold email) and its replies are read over
# IMAP for change requests. Zoho is shared with the other outreach engine, so websites take at most PITCH_ZOHO_DAILY.
# Without it they keep going through Resend as Nikko, with replies to SUPPORT_EMAIL.
PITCH_FROM_NAME = _s("PITCH_FROM_NAME", f"Nikko at {BRAND}")
PITCH_RESEND_ADDR = _s("PITCH_RESEND_ADDR", "nikko@notify.reelkix.com")
ZOHO_APP_PASSWORD = _s("ZOHO_APP_PASSWORD")
ZOHO_ADDR = _s("ZOHO_ADDR", "nikko@getreelkix.com")
ZOHO_SMTP_HOST = _s("ZOHO_SMTP_HOST", "smtppro.zoho.com")
ZOHO_IMAP_HOST = _s("ZOHO_IMAP_HOST", "imappro.zoho.com")
PITCH_ZOHO_DAILY = _i("PITCH_ZOHO_DAILY", 10)
# 2026-12-13 (Nikko: more sends): with Zoho set up, website pitches also go out through Resend as Nikko, at most this
# many a day (Resend free plan: 100 a day for everything). Both inside OUTREACH_DAILY_SEND_LIMIT.
PITCH_RESEND_DAILY = _i("PITCH_RESEND_DAILY", 15)
# 2026-12-14 (Nikko: "send more, the address has been sending for more than 2 weeks"): each mailbox's share grows by
# PITCH_RAMP_STEP a day-cap every week from PITCH_RAMP_FROM (the first step on that day) up to its MAX, and drops back
# to the base above when the last 7 days had a spam mark or more than PITCH_RAMP_MAX_BOUNCE hard bounces (pitch_caps).
PITCH_RAMP_FROM = _s("PITCH_RAMP_FROM", "2026-12-15")
PITCH_RAMP_STEP = _i("PITCH_RAMP_STEP", 5)
PITCH_ZOHO_MAX = _i("PITCH_ZOHO_MAX", 25)
PITCH_RESEND_MAX = _i("PITCH_RESEND_MAX", 25)
PITCH_RAMP_MAX_BOUNCE = _f("PITCH_RAMP_MAX_BOUNCE", 0.03)
# 2026-12-28 (Nikko: "Switch them"): Gmail puts everything from the Zoho address in spam (every test since Dec 7) and the
# same email from the Resend address in the inbox (Dec 16 and 28). So Google inboxes (Gmail and company addresses that Google
# runs) only get emails from the Resend address, everybody else from Zoho. Same shares a day. false = in turns, as before.
PITCH_GOOGLE_VIA_RESEND = _b("PITCH_GOOGLE_VIA_RESEND", True)
PITCH_MSGID_DOMAIN = "websites.reelkix.com"  # Message-IDs of website pitches (the other engine leaves those replies alone)
# Their new site inside the email (Nikko 2026-12-11): a phone screenshot in email 1 and the page scrolling as a GIF in
# email 2, made per business with Playwright on the scheduler and hosted on a Cloudflare Pages project that
# reelkix.com/i/* serves. Without Playwright or the Cloudflare token there's no picture and the text still works.
EMAIL_SHOTS = _b("EMAIL_SHOTS", True)
# 3D websites test (scenes.py; Nikko 2026-12-26 "Yes, build it"): half of the plumbers, roofers, electricians, landscapers and auto
# repair shops that never had an email get the 3D design. On since his "Yes, switch it on" (2026-12-31), from the first day below
# (the day the price changes, so one comparison doesn't run into another). SCENE_TEST=false stops it; who got a design keeps it.
SCENE_TEST = _b("SCENE_TEST", True)
SCENE_TEST_FROM = _s("SCENE_TEST_FROM", "2027-01-01")
SHOTS_PAGES_PROJECT = _s("SHOTS_PAGES_PROJECT", "reelkix-img")
DOMAIN_SETUP_ENABLED = _b("DOMAIN_SETUP_ENABLED", True)  # old checkout add-on (+$49); unused while DOMAIN_INCLUDED is on
PRICE_DOMAIN_SETUP = _i("PRICE_DOMAIN_SETUP_CENTS", 4900)  # $49, first year of the .com included (Nikko OK 2026-12-08)
DOMAIN_MAX_COST_CENTS = _i("DOMAIN_MAX_COST_CENTS", 2500)  # never buy a domain that costs more than this a year
DOMAIN_AUTO_RENEW = _b("DOMAIN_AUTO_RENEW", True)  # keep customer sites up after year one
# Nikko 2026-12-08: buy new .coms BY HAND until there are a few sales. A sale pushes to his phone and shows in
# /admin/local -> Sales, where he approves (bought + connected) or denies (owner picks another address).
DOMAIN_AUTO_BUY = _b("DOMAIN_AUTO_BUY", False)
CLOUDFLARE_API_TOKEN = _s("CLOUDFLARE_API_TOKEN")  # Registrar write + Pages edit + DNS edit (domains.py)
CLOUDFLARE_ACCOUNT_ID = _s("CLOUDFLARE_ACCOUNT_ID")
CF_PAGES_PROJECT = _s("CF_PAGES_PROJECT", "reelkix")
NTFY_TOPIC = _s("NTFY_TOPIC")  # phone push for sign-ups, hot leads and sales (ntfy app); blank = email alerts only
# The admin pages live on the backend only (reelkix.com doesn't proxy /admin): phone buttons and alert links go here.
ADMIN_URL = _s("ADMIN_URL", "https://reelkix-audit.onrender.com" if "reelkix.com" in BASE_URL else BASE_URL).rstrip("/")


def admin_link(path: str) -> str:
    return f"{ADMIN_URL}{path}"


# Self-serve "free website preview": a business looks itself up (one Places call per lookup)
SELF_SERVE_ENABLED = _b("SELF_SERVE_ENABLED", True)
SELF_SERVE_PER_IP_PER_DAY = _i("SELF_SERVE_PER_IP_PER_DAY", 5)
SELF_SERVE_PER_DAY = _i("SELF_SERVE_PER_DAY", 15)  # all visitors together; keeps Places inside the free tier

# ---------- retention / schedule ----------
FAILED_UPLOAD_KEEP_DAYS = _i("FAILED_UPLOAD_KEEP_DAYS", 6)  # upload of an audit we couldn't build (checked daily: gone within 7)
API_DATA_RETENTION_DAYS = _i("API_DATA_RETENTION_DAYS", 30)  # confirm vs YouTube Developer Policies
SCANNER_HOUR = _i("SCANNER_HOUR", 6)
WEEKLY_SUMMARY_WEEKDAY = _i("WEEKLY_SUMMARY_WEEKDAY", 0)  # Monday
# Comment-to-DM bot (igbot.py): keyword comment on our IG/FB posts -> one DM with the free mockup link.
# Nikko 2026-12-09: build our own, free. Stays a dry run (records matches, sends nothing) until IGBOT_ENABLED=true.
META_PAGE_TOKEN = _s("META_PAGE_TOKEN", "")  # long-lived Page token (Meta developer app, Nikko's login)
FB_PAGE_ID = _s("FB_PAGE_ID", "")
IG_USER_ID = _s("IG_USER_ID", "")  # Instagram business account id linked to the Page
IG_USERNAME = _s("IG_USERNAME", "reelkixmedia")
IGBOT_ENABLED = _b("IGBOT_ENABLED", False)
IGBOT_KEYWORDS = _s("IGBOT_KEYWORDS", "MOCKUP,WEBSITE,AUDIT")
# Wording (Nikko 2026-12-09): personal, like we made it for them; no instructions, no mention of automation.
IGBOT_PREVIEW_TEXT = _s("IGBOT_PREVIEW_TEXT", "Hey! We put together a preview of a new website for {business}: {link}\n\n"
                        "If you like it, it's yours. If not, no big deal, it comes down on its own in {days} days.")
IGBOT_ASK_TEXT = _s("IGBOT_ASK_TEXT", "Hey! Happy to put one together for you. What's the name of your business, "
                    "and what city are you in?")
# A DM (no comment) that asks for one, besides the keywords: "can you do one for me", "free preview", "new website"
IGBOT_DM_ASK_PATTERN = _s("IGBOT_DM_ASK_PATTERN", r"\b(preview|mock ?up|new (web)?site|do one for (me|us)|make (me|us) one)\b")
IGBOT_PUBLIC_REPLY = _s("IGBOT_PUBLIC_REPLY", "Sent! Check your DMs")

# ---------- spec product ads (adspec.py) ----------
# Nikko 2026-12-11: "build the spec ad engine ... but don't do videos as of yet" (the upgraded video maker is being
# made in another chat). The engine finds small online stores, reads their own public product data and writes a
# 15-second ad plan per store. Videos only once ADS_RENDER_CMD names the approved video maker; emails only once
# ADS_SEND is on (wording approved word for word); the buy button only once ADS_PRICE_CENTS is set.
ADS_FIND = _b("ADS_FIND", True)  # read stores each pass (free: Common Crawl + the stores' own public JSON)
ADS_COUNTRIES = [c.upper() for c in _list("ADS_COUNTRIES", "US")]  # US first, the world later
ADS_MIN_PRODUCTS = _i("ADS_MIN_PRODUCTS", 3)  # fewer = not really trading yet
ADS_MAX_PRODUCTS = _i("ADS_MAX_PRODUCTS", 400)  # more = a big retailer with its own ad team
# 2026-12-16 (Nikko: "businesses and products that actually sell"): the ad is for a product with real reviews
ADS_MIN_REVIEWS = _i("ADS_MIN_REVIEWS", 25)
ADS_MIN_STARS = _f("ADS_MIN_STARS", 4.0)
ADS_MIN_PRICE = _f("ADS_MIN_PRICE", 15.0)
ADS_MAX_PRICE = _f("ADS_MAX_PRICE", 150.0)
ADS_ACTIVE_DAYS = _i("ADS_ACTIVE_DAYS", 365)  # a product changed in this many days = the store is alive
ADS_STORES_PER_PASS = _i("ADS_STORES_PER_PASS", 25)
ADS_FIND_BUDGET_S = _i("ADS_FIND_BUDGET_S", 540)
ADS_FETCH_GAP_S = _f("ADS_FETCH_GAP_S", 4.0)  # Shopify rate-limits by IP across all stores: one request at a time
ADS_CC_PAGES_PER_PASS = _i("ADS_CC_PAGES_PER_PASS", 2)  # Common Crawl index pages read per pass (~20 live stores each)
ADS_CANDIDATES_MAX = _i("ADS_CANDIDATES_MAX", 600)  # stop discovering while this many stores wait to be read
ADS_SECONDS = _i("ADS_SECONDS", 15)
ADS_RENDER_CMD = _s("ADS_RENDER_CMD", "")  # the video maker, "{job}" = the job folder; blank = no videos yet
ADS_RENDER_TIMEOUT_S = _i("ADS_RENDER_TIMEOUT_S", 1800)
# 2026-12-15 (owner's rule): no video leaves before its fact check. This file is the PC's released list
# (factgate/released.json, sha256 -> record); blank or missing = every ad video is held.
VIDEO_RELEASED_LIST = _s("VIDEO_RELEASED_LIST", "")
# Nikko 2026-12-15: every sentence that goes out is fact-checked first (wording_lock.py, wording_approved.json)
WORDING_GATE = _b("WORDING_GATE", True)
# The corrected lines in creator and clip emails (fact check 2026-12-15). Nikko approved the old ones, so the new ones
# wait for their yes; then this switch and the old lines go.
CORRECTED_WORDING = _b("CORRECTED_WORDING", True)
# Daily clean-up of what is already stored: website copies of businesses that opted out, preview searches (IP address)
# older than 30 days. Deletes for good, so it waits for Nikko's yes. A new opt-out on the preview page empties its copy.
OLD_DATA_CLEANUP = _b("OLD_DATA_CLEANUP", False)
ADS_RENDER_PER_PASS = _i("ADS_RENDER_PER_PASS", 3)
# Nikko 2026-12-20: wording approved, $99, preview down 14 days after email 1, "make the backend changes so we can send".
# Only ads with a hosted video are emailed, and only fact-checked videos get hosted (ads_released.json / VIDEO_RELEASED_LIST).
ADS_SEND = _b("ADS_SEND", True)
ADS_PRICE_CENTS = _i("ADS_PRICE_CENTS", 9900)
ADS_TAKE_DOWN_DAYS = _i("ADS_TAKE_DOWN_DAYS", 14)
ADS_FOLLOWUP_DAYS = _i("ADS_FOLLOWUP_DAYS", 3)
ADS_MAX_FOLLOWUPS = _i("ADS_MAX_FOLLOWUPS", 2)
