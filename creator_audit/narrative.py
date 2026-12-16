"""Step 3: Claude writes the explanation — never the numbers.

Claude gets the metrics JSON + the ranked problem list and returns structured JSON.
Without ANTHROPIC_API_KEY a deterministic template writer is used instead (handy for
tests); its output goes through the same number check.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import config, scoring

WORDING = 2  # stored with every text; a free report written with older wording is worded again before it is shown

SYSTEM = f"""You write YouTube channel audits for {config.BRAND}. Your reader is the creator: write plainly,
directly and warmly, like a sharp friend who edits videos for a living. No hype, no filler, no emojis.

Hard rules about numbers (an automatic checker rejects your text if you break them):
- Use ONLY numbers that appear in the METRICS or PROBLEMS JSON you are given. Copy them exactly
  as written there; you may add thousands separators, a % sign or an "x" after a multiple.
- Never calculate new numbers: no differences, sums, averages, ratios, percentages or rounding of your own.
- Never abbreviate numbers (write 12,400 not 12.4K). Never invent benchmarks or industry averages.
- If you want to describe size without a number, use words ("about half", "most", "a few").
- In any free-text field that is not a video title, avoid writing numbers that are not in the data.

Every fix must be concrete and doable this week by a solo creator."""

PROBLEM_ITEM = {
    "type": "object",
    "properties": {
        "key": {"type": "string", "description": "The problem key exactly as given in PROBLEMS"},
        "title": {"type": "string", "description": "Short headline, max 10 words"},
        "evidence": {"type": "string", "description": "1-2 sentences citing the evidence numbers"},
        "fix": {"type": "string", "description": "2-4 sentences: the specific fix"},
    },
    "required": ["key", "title", "evidence", "fix"],
    "additionalProperties": False,
}


def schema_for(tier: str) -> dict:
    props: dict = {
        "summary": {"type": "string", "description": "3-4 sentence overview of the channel's situation"},
        "problems": {"type": "array", "items": PROBLEM_ITEM},
        "mascot_script": {"type": "string", "description": "Spoken script for the mascot video, plain sentences"},
    }
    if tier in ("standard", "premium", "unlock"):
        props["best_videos"] = {"type": "string", "description": "What the best performers share and why they worked, 1-2 paragraphs"}
        props["format_breakdown"] = {"type": "string", "description": "Shorts vs long-form read-out and recommendation, 1 paragraph"}
    if tier == "premium":
        props["rewrites"] = {"type": "array", "items": {
            "type": "object",
            "properties": {
                "video_id": {"type": "string"},
                "new_title": {"type": "string"},
                "thumbnail_idea": {"type": "string"},
                "why": {"type": "string"},
            },
            "required": ["video_id", "new_title", "thumbnail_idea", "why"],
            "additionalProperties": False,
        }}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


TIER_BRIEF = {
    "teaser": "This is a FREE TEASER built from public data only. Write a 2-sentence summary and exactly 1 problem "
              "(the first one in PROBLEMS). The mascot_script is a 20-30 second hook that names the one problem and "
              "says the full audit shows the rest. Do not mention prices.",
    "unlock": "Full public-data audit (no Studio analytics: there is no click-through, retention or subscriber data, "
              "so don't discuss those). Write up to 5 problems from PROBLEMS in the given order. mascot_script: 45-60 seconds.",
    "standard": "Standard audit. Write exactly 5 problems, using the first 5 in PROBLEMS in the given order. "
                "mascot_script: 45-60 seconds summarising the score, the biggest problem and the first fix.",
    "premium": "Premium audit. Write exactly 5 problems (first 5 in PROBLEMS, in order). Rewrite titles and give a "
               "thumbnail idea for each video in RECENT_UPLOADS, aimed at the creator's GOALS. (The 30- and 60-day plans are "
               "built separately.) mascot_script: a 45-60 second summary of the score and the biggest problem.",
}


@dataclass
class Narrative:
    data: dict
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    notes: list[str] = field(default_factory=list)


def _user_prompt(tier, metrics, subs, score, probs, goals, feedback) -> str:
    n = 1 if tier == "teaser" else 5
    payload = {
        "TIER": tier,
        "SCORE": score,
        "SUBSCORES": subs,
        "METRICS": {k: v for k, v in metrics.items() if k != "recent_uploads"},
        "PROBLEMS": [{"key": p["key"], "fix_type": p["fix_type"], "evidence": p["evidence"]} for p in probs[:n]],
    }
    if tier == "premium":
        payload["RECENT_UPLOADS"] = metrics.get("recent_uploads", [])
        payload["GOALS"] = goals or {}
    text = TIER_BRIEF[tier] + "\n\n" + json.dumps(payload, indent=1, default=str)
    if feedback:
        text += ("\n\nYOUR PREVIOUS DRAFT FAILED THE NUMBER CHECK. These numbers are not in the data: "
                 + ", ".join(sorted(set(feedback))) + ". Rewrite without them.")
    return text


def generate(tier, metrics, subs, score, probs, goals=None, feedback=None) -> Narrative:
    if config.ANTHROPIC_API_KEY and tier in config.CLAUDE_TIERS:
        nar = _claude(tier, metrics, subs, score, probs, goals, feedback)
    else:
        nar = _template(tier, metrics, subs, score, probs, goals)
    if tier == "premium":  # 30-day fix plan + 60-day grow plan, rule-based for every writer
        from . import planner
        nar.data.update(planner.build(metrics, probs, goals))
    nar.data["v"] = WORDING
    return nar


def shaky_cadence(metrics: dict) -> bool:
    """Numbers from before b71e93a (2026-12-15) of a channel whose videos all fall in the last 90 days: the days before
    its first video were counted as a gap, and its videos a week were divided over 90 days."""
    c = metrics["cadence"]
    return "young" not in c and 0 < metrics["channel"]["videos_analyzed"] <= (c["uploads_last_90_days"] or 0)


def current_teaser(audit: dict) -> dict:
    """A free report written before the 2026-12-15 fact check, worded again from its stored numbers. The Shorts and
    weekday findings are left out: they were worked out with the old rules."""
    shaky = shaky_cadence(audit["metrics"])
    if audit["narrative"].get("v") == WORDING and not shaky:
        return audit
    m = json.loads(json.dumps(audit["metrics"]))
    (m["outliers"].get("traits") or {}).pop("top_weekday", None)
    subs, total = audit["subscores"], audit["score"]
    if shaky and any(v is not None for k, v in subs.items() if k != "consistency"):  # its score counted those days too
        subs = {**subs, "consistency": None}
        total = scoring.overall(subs)
    probs = [p for p in scoring.problems(m, subs) if not p["key"].startswith("format_")]
    if shaky:  # upload gaps and videos a week are left out, not shown wrong
        probs = [p for p in probs if p["key"] not in ("low_cadence", "long_gap", "opportunity_consistency")]
        m["cadence"].update(uploads_per_week=None, longest_gap_days=None)
    data = _template("teaser", m, subs, total, probs, None).data
    return {**audit, "metrics": m, "problems": probs, "subscores": subs, "score": total, "narrative": {**data, "v": WORDING}}


def _claude(tier, metrics, subs, score, probs, goals, feedback) -> Narrative:
    import anthropic

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    resp = client.beta.messages.create(
        model=config.CLAUDE_MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=SYSTEM,
        output_config={"effort": config.CLAUDE_EFFORT,
                       "format": {"type": "json_schema", "schema": schema_for(tier)}},
        messages=[{"role": "user", "content": _user_prompt(tier, metrics, subs, score, probs, goals, feedback)}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined: {getattr(resp.stop_details, 'explanation', '')}")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("Claude output was cut off (max_tokens)")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return Narrative(json.loads(text), resp.model, resp.usage.input_tokens, resp.usage.output_tokens)


# ---------------------------------------------------------------- offline writer
def _fmt(v) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float) and not v.is_integer():
        return f"{v:,}"
    return f"{int(v):,}"


TEMPLATES = {
    "stalled": ("Your channel has gone quiet",
                "Your last upload was {days_since_last_upload} days ago.",
                "Post one video this week, even a short one built from footage you already have. Then lock a realistic cadence you can hold for a month."),
    "low_cadence": ("You post less than {target_per_week} videos a week",
                    "You uploaded {uploads_last_90_days} videos in the last 90 days, about {uploads_per_week} per week. Our own target is {target_per_week} per week.",
                    "Pick fixed posting days and batch-film two videos per session. Fill gaps with Shorts cut from long-form videos."),
    "long_gap": ("Your uploads have long gaps",
                 "Your longest stretch without an upload in the last 90 days was {longest_gap_days} days.",
                 "Keep one finished video in reserve at all times so a busy week never becomes a silent month."),
    "falling_views": ("Your newest videos have fewer views so far",
                      "The median of your last {recent_count} uploads is {recent_median_views} views so far, versus {previous_median_views} for the {previous_count} before, a change of {change_pct}%. Newer videos have had less time to collect views.",
                      "Go back to the topics and formats of your best recent videos and cut the ones that underperformed. Test two new title angles per video."),
    "low_ctr": ("Your click-through rate is below YouTube's usual range",
                "Your average click-through rate is {avg_ctr_pct}%. YouTube says half of all channels and videos are between 2% and 10%.",
                "Make thumbnails readable at phone size: one face or object, three words max, high contrast. Lead titles with the payoff, not the setup."),
    "recent_ctr_below_avg": ("Most of your recent uploads are below your own average click-through rate",
                             "{recent_below_avg_count} of the last {recent_count} uploads in your export are below your own average click-through rate of {avg_ctr_pct}%.",
                             "Compare your recent thumbnails side by side with your best performers and copy what those do. Use YouTube's thumbnail test on your next long video."),
    "low_longform_retention": ("Viewers leave long videos early",
                               "On average, {longform_avg_pct_viewed}% of each long video gets watched. Our own target is {target_pct}%.",
                               "Cut the intro to under fifteen seconds, deliver the promised payoff early, and trim any section that doesn't move the story forward."),
    "low_shorts_retention": ("Viewers leave your Shorts before the end",
                             "Your Shorts average {shorts_avg_pct_viewed}% viewed. Our own target is {target_pct}%.",
                             "Start on the most interesting frame, no lead-in. Keep Shorts tight and end on a loop back to the opening."),
    "low_conversion": ("Few viewers subscribe",
                       "Your Studio export shows {subs_per_1k_views} subscribers per 1,000 views. Our own target is {target_per_1k}.",
                       "Ask for the subscribe right after you deliver value, tell viewers what they'll get by subscribing, and link an end screen to a series."),
    "format_mismatch_shorts": ("Your Shorts get more views per upload than your long videos",
                               "Your Shorts (videos up to 3 minutes, or 1 minute for older ones) average {shorts_views_per_upload} views per upload against {longform_views_per_upload} for your long videos, and they are {shorts_share_pct}% of the {videos_analyzed} videos we looked at.",
                               "Add Shorts cut from each long-form video, and use them to point viewers back to the full video."),
    "format_mismatch_longform": ("Your long videos get more views per upload than your Shorts",
                                 "Your long videos average {longform_views_per_upload} views per upload against {shorts_views_per_upload} for your Shorts (videos up to 3 minutes, or 1 minute for older ones), and long videos are {longform_share_pct}% of the {videos_analyzed} videos we looked at.",
                                 "Shift effort toward long-form and use Shorts as trailers for it."),
    "outliers_not_repeated": ("Look at what your best videos share",
                              "Of the {videos_analyzed} videos we looked at, {count} got more than twice your median of {channel_median_views} views.",
                              "Make a list of what your best videos share in topic, title style and length, and build your next three videos from it."),
}


AREA_FIX = {"consistency": "long_gap", "momentum": "falling_views", "packaging": "low_ctr",
            "retention": "low_longform_retention", "conversion": "low_conversion"}  # a filler gets that area's advice


def _template(tier, metrics, subs, score, probs, goals) -> Narrative:
    n = 1 if tier == "teaser" else 5
    out_probs = []
    fm, looked_at = metrics["format_mix"], metrics["channel"]["videos_analyzed"]
    views_note = (" YouTube counts a view as soon as a video starts playing. It began doing that earlier for Shorts than "
                  "for long videos, so the two don't compare exactly.")
    for p in probs[:n]:
        t = TEMPLATES.get(p["key"])
        ev = {k: (_fmt(v) if not isinstance(v, (list, str)) else v) for k, v in p["evidence"].items()}
        if t:
            title, evidence, fix = t
            if p["key"] == "low_cadence" and not p["evidence"]["uploads_last_90_days"]:
                evidence = "You uploaded no videos in the last 90 days. Our own target is {target_per_week} per week."
            elif p["evidence"].get("young"):
                evidence = evidence.replace("in the last 90 days, about", "since your first one, about")
            title, evidence = title.format(**ev), evidence.format(**ev)
            if ev.get("top_weekday"):
                evidence += f" More than half of them went up on a {ev['top_weekday']} (UTC time)."
            if p["key"].startswith("format_"):
                evidence += views_note
            evidence = re.sub(r"(?<![\d.,])1 (video|upload)s\b", r"1 \1", evidence)
        else:  # filler: nothing is wrong in this area
            area = p["key"].replace("opportunity_", "")
            v = p["evidence"][area + "_score"]
            title = f"Room to grow: {area}"
            evidence = f"Your {area} score is {v} out of 100."
            tip = "low_shorts_retention" if area == "retention" and not fm["longform_count"] else AREA_FIX[area]
            lowest = v == min(s for s in subs.values() if s is not None)
            fix = ("This is your lowest score. " if lowest else "") + TEMPLATES[tip][2]
        out_probs.append({"key": p["key"], "title": title, "evidence": evidence, "fix": fix})

    ch = metrics["channel"].get("title") or "Your channel"
    summary = f"{ch} scores {score} out of 100. "
    first = out_probs[0]["title"] if out_probs else ""
    first = first[:1].lower() + first[1:]  # not .lower(): YouTube and Shorts keep their capital
    if probs and scoring.is_filler(probs[0]):
        summary += f"Your lowest score is for {probs[0]['key'].replace('opportunity_', '')}. "
    elif probs and not scoring.is_problem(probs[0]):
        summary += f"Where we'd start: {first}. "
    elif out_probs:
        summary += f"The biggest issue we found: {first}. "
    if tier != "teaser":
        summary += "The sections below show what's working, what isn't, and the fix for each."
    data = {"summary": summary, "problems": out_probs,
            "mascot_script": f"Hey! I looked at {ch}. Your score is {score} out of 100. "
                             + (f"Here's where I'd start: {first}. {out_probs[0]['fix']}" if out_probs else "")}
    if tier in ("standard", "premium", "unlock"):
        o = metrics["outliers"]
        if o["count"]:
            data["best_videos"] = (f"Of the {looked_at} videos we looked at, {o['count']} got more than twice your median of "
                                   f"{_fmt(o['channel_median_views'])} views. Your top video, \"{o['top'][0]['title']}\", "
                                   f"got {o['top'][0]['multiple']}x your median.")
        else:
            data["best_videos"] = (f"None of the {looked_at} videos we looked at got more than twice your median views, "
                                   "so the next step is testing new angles.")
        data["format_breakdown"] = "" if looked_at < 2 else (
            f"Of the {looked_at} videos we looked at, {fm['shorts_share_pct']}% are Shorts and "
            f"{fm['longform_share_pct']}% are long videos. ")
        if fm["shorts_count"] and fm["longform_count"]:
            data["format_breakdown"] += (f"Shorts average {_fmt(fm['shorts_views_per_upload'])} views per upload, long videos "
                                         f"{_fmt(fm['longform_views_per_upload'])}. ")
        if not any(p["key"].startswith("format_") for p in out_probs):  # said once: else it is with that problem
            data["format_breakdown"] += ("We count videos up to 3 minutes as Shorts, or up to 1 minute if they are from "
                                         "before YouTube raised the limit.")
            if fm["shorts_count"] and fm["longform_count"]:
                data["format_breakdown"] += views_note
        data["format_breakdown"] = data["format_breakdown"].strip()
    if tier == "premium":
        from . import planner
        data["rewrites"] = planner.title_checks(metrics)  # rule-based fixes; an AI writer gives full rewrites
    return Narrative(data, "template", 0, 0, ["template writer (no ANTHROPIC_API_KEY)"])
