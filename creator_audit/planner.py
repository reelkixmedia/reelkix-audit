"""The Premium plan: 60 days, the first 30 to fix and the next 30 (days 31-60) to grow, built by rules from the
creator's own audit (top problems, best videos, format mix) and goals (posting capacity, what to grow).

Deterministic and free (no AI). Text avoids writing digits except inside quoted video titles, so it
passes the same number check as everything else in the report. Each entry: day, format, theme, idea.
Advice that only works on long videos (thumbnail test, end screens, clickable links) is never given for a Short.
"""
from __future__ import annotations

import re

ORDINAL = ["one", "two", "three", "four", "five", "six", "seven", "eight"]

# posting slots per week as (weekday offset 0-6, format); "main" = the channel's stronger format
CAPACITY = {
    "1 video a week": [(1, "main")],
    "2 videos a week": [(1, "main"), (4, "main")],
    "3+ videos a week": [(0, "main"), (2, "short"), (4, "main")],
    "1 long-form + 3 Shorts a week": [(1, "long-form"), (2, "short"), (4, "short"), (6, "short")],
    "Daily Shorts": [(d, "short") for d in range(7)],
}
CAPACITY_WORDS = {
    "1 video a week": "one video a week",
    "2 videos a week": "two videos a week",
    "3+ videos a week": "three uploads a week",
    "1 long-form + 3 Shorts a week": "one long-form video and three Shorts a week",
    "Daily Shorts": "a Short every day",
}

# (theme of the week, what to do with a long video, what to do with a Short)
FIX_ACTION = {
    "cadence": ("Stay consistent", "Batch-film this with your next upload so one finished video is always in reserve.",
                "Batch-film this with your next upload so one finished video is always in reserve."),
    "packaging": ("Win the click", "Make two thumbnails and test them in YouTube Studio (on a computer, with advanced features on); lead the title with the payoff.",
                  "Open on a frame that shows the payoff, and lead the title with it."),
    "retention_long": ("Keep them watching", "Open on the payoff, keep the intro very short, and cut every section that doesn't move the video forward.",
                       "Start on the strongest frame with no lead-in, and loop the ending back to the opening."),
    "retention_short": ("Hold them to the end", "Open on the payoff, keep the intro very short, and cut every section that doesn't move the video forward.",
                        "Start on the strongest frame with no lead-in, and loop the ending back to the opening."),
    "conversion": ("Turn viewers into subscribers", "Ask for the subscribe right after the main payoff and add an end screen that points to a related video.",
                   "Ask for the subscribe right after the main payoff."),
    "format_shorts": ("Lean into Shorts", "Plan one moment in it that you can cut into a Short.",
                      "Cut it from one of your long videos and point it at the full video."),
    "format_long": ("Lean into long-form", "Go deeper into the topic than a Short can.",
                    "Make it a trailer for one of your long videos."),
    "content_direction": ("Go back to what works", "Pick the topic from your most-viewed videos, not a brand-new experiment.",
                          "Pick the topic from your most-viewed videos, not a brand-new experiment."),
}
GOAL_PUSH = {
    "Subscribers": ("Subscriber push", "Make it an episode of a named series and tell viewers to subscribe for the next one.",
                    "Make it an episode of a named series and tell viewers to subscribe for the next one."),
    "Views": ("Views push", "Cut a Short from it that teases the payoff and points to the full video.",
              "Open on the payoff and say what it's about in the first seconds."),
    "Watch time / monetization": ("Watch-time push", "Make this a deeper, longer video and add an end screen that points to a playlist of related videos.",
                                  "Make it the first part of a story and continue it in the next one."),
    "Sponsorship-ready audience": ("Sponsor-ready push", "Keep it squarely in your niche and plan a natural spot a sponsor segment could fit.",
                                   "Keep it squarely in your niche and plan a natural spot a sponsor segment could fit."),
    "Sales of my own product": ("Sales push", "Show your product solving the problem in this video and put the link in the description.",
                                "Show your product solving the problem and say where to find it. Links in a Short's description or comments can't be clicked."),
}
GOAL_WORDS = {"Sales of my own product": "sales of your own product",
              "Sponsorship-ready audience": "an audience sponsors want to reach"}


def _action_for(problem: dict, metrics: dict) -> tuple[str, str, str]:
    key, ft = problem.get("key", ""), problem.get("fix_type", "")
    if key == "low_shorts_retention":
        return FIX_ACTION["retention_short"]
    if key == "format_mismatch_shorts":
        return FIX_ACTION["format_shorts"]
    if key == "format_mismatch_longform":
        return FIX_ACTION["format_long"]
    if ft == "retention":
        return FIX_ACTION["retention_long"]
    if ft == "format":
        fm = metrics.get("format_mix", {})
        better_shorts = (fm.get("shorts_views_per_upload") or 0) > (fm.get("longform_views_per_upload") or 0)
        return FIX_ACTION["format_shorts" if better_shorts else "format_long"]
    return FIX_ACTION.get(ft, FIX_ACTION["content_direction"])


def _main_format(metrics: dict, problems: list[dict]) -> str:
    keys = {p.get("key") for p in problems}
    if "format_mismatch_shorts" in keys:
        return "short"
    if "format_mismatch_longform" in keys:
        return "long-form"
    fm = metrics.get("format_mix", {})
    return "short" if (fm.get("shorts_share_pct") or 0) >= 70 else "long-form"


def _topics(metrics: dict, niche: str) -> list[str]:
    """Rotating sources for video ideas, taken from the creator's own best videos."""
    out = []
    for v in metrics.get("outliers", {}).get("top", [])[:3]:
        out.append(f'Revisit the topic of "{v["title"]}" with a fresh angle.')
    words = metrics.get("outliers", {}).get("traits", {}).get("common_title_words") or []
    if words:
        out.append(f"Build the title around a word that comes up in the titles of your best videos: {', '.join(words[:3])}.")
    subject = niche if niche and not re.search(r"\d", niche) else "your niche"
    out.append(f"Answer a question viewers ask about {subject}.")
    out.append(f"Make the most useful beginner video you can about {subject}.")
    return out


def _week(day_offset: int, slots, theme: str, action: tuple[str, str], topics: list[str], ti: list[int], main: str) -> list[dict]:
    """action: what to do with a long video, what to do with a Short."""
    rows = []
    for off, fmt in slots:
        fmt = main if fmt == "main" else fmt
        idea = f"{topics[ti[0] % len(topics)]} {action[fmt == 'short']}"
        ti[0] += 1
        rows.append({"day": day_offset + off + 1, "format": fmt, "theme": theme, "idea": idea})
    return rows


def build(metrics: dict, problems: list[dict], goals: dict | None) -> dict:
    goals = goals or {}
    capacity = goals.get("posting_capacity") or "2 videos a week"
    slots = CAPACITY.get(capacity, CAPACITY["2 videos a week"])
    goal = goals.get("goal") or "Views"
    main = _main_format(metrics, problems)
    topics = _topics(metrics, (goals.get("niche") or "").strip())
    ti = [0]
    # one distinct focus per week, in problem order (two packaging problems -> one packaging week)
    focus: list[tuple[str, str, str]] = []
    for p in problems:
        act = _action_for(p, metrics)
        if act not in focus and act != FIX_ACTION["content_direction"]:
            focus.append(act)
    for extra in ("cadence", "packaging", "retention_long", "conversion"):  # fill up when few problems
        if len(focus) >= 3:
            break
        if FIX_ACTION[extra] not in focus:
            focus.append(FIX_ACTION[extra])

    # ---- days 1-30: fix the top problems, then double down
    plan30: list[dict] = []
    for w in range(4):
        if w < 3:
            theme, *action = focus[w]
            theme = f"Week {ORDINAL[w]}: {theme}"
        else:
            theme, action = f"Week {ORDINAL[w]}: Double down", FIX_ACTION["content_direction"][1:]
        plan30 += _week(w * 7, slots, theme, action, topics, ti, main)
    plan30 = [r for r in plan30 if r["day"] <= 29]
    plan30.append({"day": 30, "format": "review", "theme": "Check-in",
                   "idea": "In YouTube Studio, compare your latest uploads' click-through rate and average percentage viewed "
                           "with this report. Keep what moved, drop what didn't."})

    # ---- days 31-60: grow
    gtheme, *gaction = GOAL_PUSH.get(goal, GOAL_PUSH["Views"])
    usual = "Keep this one in the planned format, so you have something to compare with."
    weeks60 = [
        ("Week five: Start a series", ["Make it an episode of a named series built on the topic of one of your most-viewed videos, with the same title style each time."] * 2),
        (f"Week six: {gtheme}", gaction),
        ("Week seven: Format experiment", [usual] * 2),
        ("Week eight: Lock in the habit", ["Keep the same posting days as in the last weeks; consistency is the goal now."] * 2),
    ]
    plan60: list[dict] = []
    for w, (theme, action) in enumerate(weeks60):
        rows = _week(30 + w * 7, slots, theme, action, topics, ti, main)
        if w == 2:  # the experiment week switches format once (day 45 is the check-in, so that slot isn't used)
            free = [r for r in rows if r["day"] != 45]
            r = next((r for r in free if r["format"] == main), free[0])
            if r["format"] == "short":
                r["format"], new = "long-form", "Make this one a long video instead of a Short, and compare it with the other uploads of this plan."
            else:
                r["format"], new = "short", "Make this one a Short instead of a long video, and compare it with the other uploads of this plan."
            r["idea"] = r["idea"].replace(usual, new)
        plan60 += rows
    plan60 = [r for r in plan60 if r["day"] <= 59 and r["day"] != 45]
    plan60.append({"day": 45, "format": "review", "theme": "Mid-point check-in",
                   "idea": "Compare the series episodes with your other uploads. If the series is ahead, give it the next slot too."})
    plan60.append({"day": 60, "format": "review", "theme": "Re-audit",
                   "idea": "Run a fresh audit (it's a new order) and compare the new score with this one. We email you the link around this day."})
    plan60.sort(key=lambda r: r["day"])

    cap_words = CAPACITY_WORDS.get(capacity, "a steady rhythm")
    goal_words = GOAL_WORDS.get(goal, goal.lower())
    return {
        "plan_intro": (f"Your first month takes one fix a week and ends with a week on the topics of your most-viewed videos. "
                       f"Posting rhythm: {cap_words}, aimed at {goal_words}."),
        "schedule": plan30,
        "plan60_intro": ("Days thirty-one to sixty build on those fixes: a series on a topic from your most-viewed videos, a push for "
                         f"{goal_words}, one format experiment, and at the end a reminder to run a fresh audit."),
        "schedule60": plan60,
    }


def title_checks(metrics: dict) -> list[dict]:
    """Rule-based title and thumbnail fixes for recent uploads (used when no AI writer is set)."""
    traits = metrics.get("outliers", {}).get("traits", {})
    hit_words = traits.get("outlier_median_title_words")
    common = traits.get("common_title_words") or []
    avg_ctr = (metrics.get("packaging") or {}).get("avg_ctr_pct")
    out = []
    for v in metrics.get("recent_uploads", []):
        n = len(v["title"].split())
        tips = []
        if hit_words and n > hit_words + 2:
            tips.append("It's longer than the titles of your best videos usually are; cut it down to the payoff.")
        elif hit_words and n < hit_words - 2:
            tips.append("It's shorter than the titles of your best videos usually are; add what the viewer gets.")
        if common and not any(w.lower() in v["title"].lower() for w in common):
            tips.append(f"Words that come up in the titles of your best videos: {', '.join(common[:2])}. Work one in if it fits.")
        if avg_ctr and v.get("ctr_pct") is not None and v["ctr_pct"] < avg_ctr:
            tips.append("Its click-through rate is below your channel average, so try a different "
                        + ("title and opening frame." if v.get("short") else "thumbnail first."))
        if not tips:
            tips.append("Lead with the result the viewer gets, then the topic.")
        out.append({"video_id": v["video_id"], "new_title": "",
                    "thumbnail_idea": ("Pick a frame with one clear subject that still reads at phone size." if v.get("short") else
                                       "One clear subject, a short caption of a few words, high contrast so it reads at phone size."),
                    "why": " ".join(tips)})
    return out
