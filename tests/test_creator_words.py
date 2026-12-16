"""What the free creator report, its emails and the paid creator reports say has to be true (2026-12-15 fact check).
Offline.

    python tests/test_creator_words.py
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="creator_words_")
os.environ.update({"DATA_DIR": TMP, "CREATOR_LANE_ON": "true", "CLIP_LANE_ON": "true", "EMAIL_DOMAIN_CHECK": "false", "HOLD_RISKY_ADDRESSES": "false", "YOUTUBE_API_KEY": "fake", "ANTHROPIC_API_KEY": "",
                   "STRIPE_SECRET_KEY": "", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw", "BASE_URL": "http://testserver",
                   "WORDING_GATE": "false", "PREMIUM_ENABLED": "true", "CORRECTED_WORDING": "true"})
os.environ.pop("DATABASE_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from creator_audit import config, db, emailer, metrics, narrative, outreach, pipeline, planner, report, scoring  # noqa: E402
from creator_audit.app import app  # noqa: E402

NOW = db.now()


def vids(rows) -> list[dict]:
    """rows: (days ago, seconds, views)"""
    return [{"video_id": f"v{i}", "title": f"Easy workout {'abcdefghij'[i % 10]}", "views_public": v, "duration": s,
             "published": db.iso(NOW - timedelta(days=d))} for i, (d, s, v) in enumerate(rows)]


def measure(rows, **studio):
    df = metrics.merge_sources(None, vids(rows))
    for k, v in studio.items():
        df[k] = v
    m = metrics.compute(df, {"id": "c", "title": "Jo"}, NOW)
    s = scoring.subscores(m)
    return m, s, scoring.overall(s), scoring.problems(m, s)


def write(tier, got, goals=None) -> dict:
    """The text the real pipeline would store, number check included."""
    m, s, score, probs = got
    nar, _, _, fails = pipeline._write_checked(tier, m, s, score, probs, goals)
    assert fails == 0
    return nar.data


STEADY = [(i * 3, 600, 1000) for i in range(60)]  # regular uploads, flat views: nothing wrong


def test_what_counts_as_a_short():
    def one(day, seconds):
        row = {"video_id": "v", "title": "t", "views_public": 1, "duration": seconds, "published": day}
        return bool(metrics.merge_sources(None, [row])["is_short"].iloc[0])
    assert one("2024-10-15T00:00:00Z", 180) and not one("2024-10-15T00:00:00Z", 181)
    assert one("2024-10-14T23:59:00Z", 60) and not one("2024-10-14T23:59:00Z", 61)
    assert not one("2025-01-01T00:00:00Z", 0)


def test_weekday_only_when_it_is_a_pattern():
    monday = next(d for d in range(1, 8) if (NOW - timedelta(days=d)).weekday() == 0)
    def hits(days):
        return measure([(d, 600, 1000) for d in range(300, 340)] + [(d, 600, 9000) for d in days])
    for days, named in (([monday] * 1, None), ([monday, monday + 7, monday + 14], None),
                        ([monday, monday + 7, monday + 15, monday + 16], None),
                        ([monday, monday + 7, monday + 14, monday + 15], "Monday")):
        m, s, score, probs = hits(days)
        assert m["outliers"]["traits"]["top_weekday"] == named, days
        p = [p for p in probs if p["key"] == "outliers_not_repeated"]
        assert bool(p) == (len(days) > 1), "one hit has nothing to share a pattern with"
        if p:
            t = narrative._template("teaser", m, s, score, p, None).data["problems"][0]
            assert t["title"] == "Look at what your best videos share"
            assert ("Monday (UTC time)" in t["evidence"]) == bool(named), t


def test_own_targets_and_youtubes_range():
    for ctr, flagged in ((1.9, True), (3.7, False)):
        got = measure(STEADY, ctr=ctr, impressions=1000, avg_pct_viewed=30.0, subs_gained=1)
        assert ("low_ctr" in [p["key"] for p in got[3]]) == flagged
    got = measure(STEADY, ctr=1.5, impressions=1000, avg_pct_viewed=30.0, subs_gained=1)
    text = json.dumps(write("standard", got))
    assert "between 2% and 10%" in text and "Our own target is 35%" in text and "Our own target is 2." in text
    assert "You gain" not in text
    got = measure([(d, 45, v) for d, _, v in STEADY], ctr=5, impressions=1000, avg_pct_viewed=60.0, subs_gained=1)
    text = json.dumps(write("standard", got))
    assert "Viewers leave your Shorts before the end" in text and "Our own target is 70%" in text


def test_every_line_is_about_what_was_measured():
    got = measure([(40 + i * 9, 600, 100 if i < 10 else 1000) for i in range(13)])
    data = write("unlock", got)
    by = {p["key"]: p for p in data["problems"]}
    n = got[0]["cadence"]["days_since_last_upload"]
    assert by["stalled"]["evidence"] == f"Your last upload was {n} days ago."
    assert by["low_cadence"]["title"] == "You post less than 2 videos a week"
    assert by["long_gap"]["title"] == "Your uploads have long gaps"
    assert "last 10 uploads is 100 views so far, versus 1,000 for the 3 before" in by["falling_views"]["evidence"]
    for bad in ("algorithm", "momentum to", "resetting", "why they worked", "swiped", "channels for creators"):
        assert bad not in json.dumps(data), bad
    one = narrative._template("teaser", *measure([(5, 600, 10)] + [(d, 600, 10) for d in range(200, 230)]), None).data
    assert "You uploaded 1 video in the last 90 days" in one["problems"][0]["evidence"], one


def test_shorts_and_long_videos_are_explained_once():
    rows = [(i * 3, 45 if i % 5 == 0 else 600, 9000 if i % 5 == 0 else 1000) for i in range(60)]
    data = write("unlock", measure(rows))
    text = " ".join([data["format_breakdown"]] + [p["evidence"] for p in data["problems"]])
    assert "format_mismatch_shorts" in [p["key"] for p in data["problems"]]
    assert text.count("YouTube counts a view as soon as") == 1 and text.count("videos up to 3 minutes") == 1, text
    rows = [(i * 3, 45 if i % 2 else 600, 1000) for i in range(60)]
    data = write("unlock", measure(rows))
    assert data["format_breakdown"].count("videos up to 3 minutes") == 1 and "counts a view" in data["format_breakdown"]
    assert "n/a" not in write("unlock", measure(STEADY))["format_breakdown"]


def test_fillers():
    got = measure(STEADY)
    assert all(scoring.is_filler(p) for p in got[3]) and scoring.more_findings(got[3]) == 0
    data = write("unlock", got)
    low = min(v for v in got[1].values() if v is not None)
    for p, meta in zip(data["problems"], got[3]):
        is_low = list(meta["evidence"].values())[0] == low
        assert p["fix"].startswith("This is your lowest score.") == is_low and "problems above" not in p["fix"], p
        assert len(p["fix"]) > 40
    assert "biggest issue" not in data["summary"]


def test_plan_advice_fits_the_format():
    long_only = ("end screen", "test them in YouTube Studio", "link in the description", "Cut a Short from it")
    for rows in (STEADY, [(d, 45, v) for d, _, v in STEADY]):
        got = measure(rows, ctr=1.5, impressions=1000, avg_pct_viewed=20.0, subs_gained=1)
        for cap in planner.CAPACITY:
            for goal in planner.GOAL_PUSH:
                data = write("premium", got, {"posting_capacity": cap, "goal": goal, "niche": "home workouts"})
                for r in data["schedule"] + data["schedule60"]:
                    if r["format"] == "short":
                        assert not any(x in r["idea"] for x in long_only), (cap, goal, r)
                week7 = [r for r in data["schedule60"] if r["theme"].startswith("Week seven")]
                new = [r for r in week7 if "Make this one a" in r["idea"]]
                assert len(new) == 1, (cap, week7)
                if cap != "Daily Shorts":  # the stronger format is what gets switched for once
                    assert (new[0]["format"] == "short") == (rows is STEADY), (cap, new)
                assert "best perform" not in json.dumps(data) and "already work" not in json.dumps(data)
                assert ("a Short instead" in new[0]["idea"]) == (new[0]["format"] == "short")
                assert all("planned format" in r["idea"] for r in week7 if r is not new[0])
                text = data["plan_intro"] + data["plan60_intro"]
                assert "my own" not in text and "growth" not in text and "costing" not in text
                assert "a new order" in data["schedule60"][-1]["idea"] and "shows your new score" not in json.dumps(data)


def test_young_and_very_busy_channels():
    """The days before the first video we know are not a gap and don't thin out the weekly number."""
    m, s, _, probs = measure([(i * 3 + 1, 600, 1000) for i in range(14)])      # first video 40 days ago
    assert m["cadence"]["longest_gap_days"] == 3 and 2.2 <= m["cadence"]["uploads_per_week"] <= 2.6, m["cadence"]
    assert not {"long_gap", "low_cadence"} & {p["key"] for p in probs}
    m, *_ = measure([(i / 4, 600, 1000) for i in range(200)])                  # 4 a day: the newest 200 reach back 50 days
    assert m["cadence"]["longest_gap_days"] <= 1 and 27 <= m["cadence"]["uploads_per_week"] <= 29, m["cadence"]
    assert scoring.subscores(m)["consistency"] == 100, "no gap at all is not a 90-day gap"
    m, *_ = measure([(1, 600, 10), (200, 600, 10)])                            # an old channel: the gap is real
    assert m["cadence"]["longest_gap_days"] >= 85 and m["cadence"]["uploads_per_week"] == 0.1, m["cadence"]
    assert measure([(0, 600, 10)])[0]["cadence"]["uploads_per_week"] == 1.0
    for videos, line in (([(2, 600, 10)], "You uploaded 1 video since your first one, about 1 per week."),
                         ([(2, 600, 10), (200, 600, 10)], "You uploaded 1 video in the last 90 days, about 0.1 per week."),
                         ([(100, 600, 10), (200, 600, 10)], "You uploaded no videos in the last 90 days. Our own")):
        m, s, score, probs = measure(videos)
        nar = narrative._template("standard", m, s, score, probs, None).data
        said = {p["key"]: p["evidence"] for p in nar["problems"]}
        assert said["low_cadence"].startswith(line), said
        assert len(videos) > 1 or "Of the 1 " not in nar["format_breakdown"], nar["format_breakdown"]


def test_good_news_is_never_called_a_problem():
    from creator_audit import video
    hits = measure([(i * 3, 600, 9000 if i in (5, 20, 33) else 1000) for i in range(60)])
    assert hits[3][0]["key"] == "outliers_not_repeated"
    for got, start in ((hits, True), (measure(STEADY), True), (measure(QUIET), False)):
        data = write("premium", got, {"posting_capacity": "2 videos a week", "goal": "Views"})
        audit = {"metrics": got[0], "score": got[2], "subscores": got[1], "narrative": data}
        pipeline._deliver({"tier": "premium", "email": "jo@example.com", "report_token": "t", "id": None, "order_id": None},
                          audit, None)
        mail = sorted(config.OUTBOX_DIR.glob("*delivery*"))[-1].read_text()
        spoken = " ".join(x["text"] for x in video.segments({}, audit))
        assert ("Where to start: " in mail) == start and ("Biggest issue: " in mail) != start, mail
        assert ("Point one" in spoken) == start and ("Problem one" in spoken) != start
        assert ("Here's what to do." in spoken) == start and "holding you back" not in spoken
        if start:
            assert "biggest issue" not in data["summary"]


def test_a_job_the_server_dropped_is_not_forgotten():
    oid = db.insert("orders", {"tier": "standard", "price_cents": 1999, "status": "paid", "email": "jo@example.com",
                               "upload_token": db.token(), "created_at": db.iso()})
    jid = db.insert("jobs", {"kind": "audit", "tier": "standard", "order_id": oid, "status": "running", "csv_path": "x",
                             "started_at": db.iso(NOW - timedelta(days=9)), "created_at": db.iso(NOW - timedelta(days=9))})
    res = pipeline.problem_jobs()
    j = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    assert j["status"] == "failed" and j["csv_path"] is None and res["open"] >= 1, (dict(j), res)


def _prospect(rows, read_days_ago=0.0, old_words=None, **kw):
    m, s, score, probs = measure(rows)
    read = db.iso(NOW - timedelta(days=read_days_ago))
    nar = old_words or write("teaser", (m, s, score, probs))
    pid = db.insert("prospects", {"channel_id": "UC" + db.token(), "channel_title": "Jo", "niche": "x", "stage": "approved",
                                  "teaser_token": db.token(), "emails_sent": 0, "api_data_fetched_at": read,
                                  "teaser_expires_at": db.iso(NOW + timedelta(days=30 - read_days_ago)),
                                  "created_at": read, "updated_at": read, **kw})
    jid = db.insert("jobs", {"kind": "teaser", "tier": "teaser", "teaser_id": pid, "status": "done", "created_at": read})
    db.insert("audit_log", {"job_id": jid, "tier": "teaser", "metrics_json": db.dumps(m), "score": score,
                            "subscores_json": db.dumps(s), "narrative_json": db.dumps(nar), "created_at": read})
    db.update("prospects", pid, {"teaser_job_id": jid})
    return db.q1("SELECT * FROM prospects WHERE id=?", (pid,))


QUIET = [(40 + i * 9, 600, 1000) for i in range(30)]


def test_free_page_shows_what_there_is():
    c = TestClient(app)
    for rows in (QUIET, STEADY, [(i * 3, 600, 100 if i < 10 else 1000) for i in range(60)]):
        more = scoring.more_findings(measure(rows)[3])
        t = c.get(f"/t/{_prospect(rows)['teaser_token']}").text
        assert t.count("Hidden problem title goes here") == more
        assert ("Unlock full public audit" in t) == bool(more), more
        assert f"public data from {NOW:%B} {NOW.day}, {NOW.year}" in t
        for bad in ("Five sub-scores", "why they worked", "what to post more of"):
            assert bad not in t
    assert scoring.more_findings(measure(QUIET)[3]) >= 1 and "Where to start" in c.get(
        f"/t/{_prospect(STEADY)['teaser_token']}").text


def test_old_free_reports_are_worded_again():
    old = {"summary": "s", "problems": [{"key": "stalled", "title": "Your channel has gone quiet", "fix": "f",
                                         "evidence": "Your last upload was 40 days ago, and the algorithm stops testing channels."}]}
    p = _prospect(QUIET, read_days_ago=3, old_words=old)
    t = TestClient(app).get(f"/t/{p['teaser_token']}").text
    assert "algorithm" not in t and "Your last upload was 40 days ago." in t
    assert "algorithm" not in outreach._outreach_email(p, outreach._teaser_bits(p), 0)[2]


def test_old_upload_numbers_of_a_young_channel():
    """Before 2026-12-15 the days before a young channel's first video counted as a gap: never shown or sent again."""
    for views in (lambda i: 1000, lambda i: 100 if i < 10 else 1000):
        p = _prospect([(i * 3 + 1, 600, views(i)) for i in range(20)], read_days_ago=3)            # first video 58 days ago
        a = db.q1("SELECT * FROM audit_log WHERE job_id=?", (p["teaser_job_id"],))
        m = json.loads(a["metrics_json"])
        m["cadence"].pop("young")
        m["cadence"].update(uploads_per_week=1.6, longest_gap_days=33)
        bad = {"summary": "s", "v": narrative.WORDING, "problems": [{"key": "long_gap", "title": "t", "fix": "f", "evidence":
               "Your longest stretch without an upload in the last 90 days was 33 days."}]}
        db.update("audit_log", a["id"], {"metrics_json": db.dumps(m), "narrative_json": db.dumps(bad)})
        page = TestClient(app).get(f"/t/{p['teaser_token']}").text
        assert "33 days" not in page and "<b>1.6</b>" not in page and "Your longest stretch" not in page
        bits = outreach._teaser_bits(p)
        assert bits["shaky"] and bits["problem"]["key"] not in ("long_gap", "low_cadence", "opportunity_consistency"), bits
        assert not outreach._teaser_bits(_prospect(QUIET))["shaky"]


def test_emails():
    p = _prospect(QUIET, read_days_ago=5)
    bits = outreach._teaser_bits(p)
    read = NOW - timedelta(days=5)
    assert f"Your last upload was 40 days ago (as of {read:%B} {read.day})." in outreach._outreach_email(p, bits, 0)[2]
    fresh = _prospect(QUIET)
    assert "Your last upload was 40 days ago." in outreach._outreach_email(fresh, outreach._teaser_bits(fresh), 0)[2]
    second = outreach._outreach_email(p, bits, 1)[2]
    assert "The rest is" not in second and "(the full audit is a paid extra)" in second
    # the last email names the day the page really goes: the numbers are wiped 30 days after they were read
    p = _prospect(QUIET, read_days_ago=20)
    db.update("prospects", p["id"], {"teaser_expires_at": db.iso(NOW + timedelta(days=30))})  # send_due moved it
    ends = outreach.page_ends(db.q1("SELECT * FROM prospects WHERE id=?", (p["id"],)))
    assert abs((ends - NOW - timedelta(days=10)).total_seconds()) < 5
    day = ends - timedelta(hours=5)
    last = outreach._outreach_email(p, outreach._teaser_bits(p), 2)[2]
    assert f"comes down on {day:%A, %B} {day.day}." in last and "this week" not in last
    c = TestClient(app)
    assert c.get(f"/t/{p['teaser_token']}").status_code == 200
    db.update("prospects", p["id"], {"api_data_fetched_at": db.iso(NOW - timedelta(days=30, minutes=1))})
    assert c.get(f"/t/{p['teaser_token']}").status_code == 410


def test_footers_say_where_the_address_came_from():
    def prospect(source):
        pid = db.insert("prospects", {"channel_id": "UC" + db.token(), "contact_source": source, "stage": "approved",
                                      "created_at": db.iso(), "updated_at": db.iso()})
        return {"prospect_id": pid}, "outreach"

    def lead(feed):
        lid = db.insert("clip_leads", {"feed_url": feed, "show": "S", "email": f"{db.token()}@x.test", "stage": "approved",
                                       "created_at": db.iso(), "updated_at": db.iso()})
        return {"clip_lead_id": lid}, "clip_pitch"
    for (ref, kind), want in (
            (prospect("published in their YouTube channel description (youtube.com/channel/UC1)"), "published in your channel description."),
            (prospect("published on their website (https://a.test)"), "on the website linked in your channel description."),
            (prospect("https://linkinbio.test/jo"), "published online."),
            (lead("https://www.twitch.tv/jo"), "on your Twitch page."), (lead("https://kick.com/jo"), "on your Kick page."),
            (lead("https://www.youtube.com/@jo"), "on your YouTube channel or a page linked there."),
            (lead("https://feeds.sidekick.com/1.xml"), "in your podcast's public feed or on its website.")):
        eid = emailer.send(kind, f"{db.token()}@x.test", "s", "<p>h</p>", "t", **ref)
        tok = db.q1("SELECT token FROM emails WHERE id=?", (eid,))["token"]
        assert want in emailer._footer_html(kind, tok), want
        if kind == "clip_pitch":
            assert want in emailer._footer_text(kind, tok)


def test_reports_render():
    m, s, score, probs = measure([(40 + i * 9, 600, 100) for i in range(8)], ctr=1.5, impressions=1000, avg_pct_viewed=30.0,
                                 subs_gained=1)
    assert s["momentum"] is None
    data = write("premium", (m, s, score, probs), {"posting_capacity": "Daily Shorts", "goal": "Views"})
    audit = {"metrics": m, "subscores": s, "score": score, "narrative": data, "problems": probs}
    html = report.render_html({"tier": "premium"}, audit, prices={"standard": 1, "premium": 1, "unlock": 1}, teaser=False)
    assert "not enough videos yet" in html and "numbers from" in html and "days 31 to 60: grow" in html
    assert "last 8" in html and not re.search(r"\{\w+\}", html.split("</style>")[-1])
    assert report.render_pdf({"tier": "premium"}, audit, Path(TMP) / "a.pdf").stat().st_size > 2000


if __name__ == "__main__":
    db.init()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(name, "OK")
    print("CREATOR WORDS PASSED")
