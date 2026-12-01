"""Routes for podcast clip outreach: the /admin/clips board (review + approve) and the PC worker API."""
from __future__ import annotations

import json

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import clips, config
from .app import _worker, admin, app, msg, page


def _back(tab: str = "review", lid: int | None = None) -> RedirectResponse:
    return RedirectResponse(f"/admin/clips?tab={tab}" + (f"#l{lid}" if lid else ""), status_code=303)


@app.get("/admin/clips", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_clips(tab: str = "review"):
    items, counts = clips.board(tab)
    return page("admin_clips.html", items=items, counts=counts, tab=tab, board=clips.BOARD, stats=clips.stats(), cfg=config)


@app.post("/admin/clips/{lid}/approve", dependencies=[Depends(admin)])
def admin_clip_approve(lid: int, subject: str = Form(...), body: str = Form(...)):
    try:
        clips.approve(lid, subject, body.replace("\r\n", "\n"))
    except ValueError as e:
        return msg("Couldn't approve", str(e), 400)
    return _back("review")


@app.post("/admin/clips/{lid}/mark", dependencies=[Depends(admin)])
def admin_clip_mark(lid: int, stage: str = Form(...), reason: str = Form(""), tab: str = Form("review")):
    try:
        clips.mark(lid, stage, reason or None)
    except ValueError as e:
        return msg("Couldn't update", str(e), 400)
    return _back(tab)


@app.post("/admin/clips/{lid}/bump", dependencies=[Depends(admin)])
def admin_clip_bump(lid: int):
    clips.bump(lid)
    return _back("new")


@app.post("/admin/clips/send", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_clip_send():
    return msg("Clip send run finished", json.dumps(clips.send_due(ignore_hours=True)))


# ------------------------------------------------------------------ PC worker API (X-Worker-Key)
@app.post("/api/clips/leads", dependencies=[Depends(_worker)])
async def api_clip_leads(request: Request):
    data = await request.json()
    if not isinstance(data, list):
        raise HTTPException(400, "expected a list of leads")
    return clips.upsert_leads(data)


@app.post("/api/clips/retire", dependencies=[Depends(_worker)])
async def api_clip_retire(request: Request):
    d = await request.json()
    feeds = d.get("feed_urls") if isinstance(d, dict) else None
    if not isinstance(feeds, list):
        raise HTTPException(400, "expected {feed_urls: [...], reason}")
    return {"retired": clips.retire([str(f) for f in feeds], str(d.get("reason") or "retired"))}


@app.post("/api/clips/claim", dependencies=[Depends(_worker)])
def api_clip_claim(lead_id: int | None = None):
    return clips.claim(lead_id) or {}


@app.post("/api/clips/{lid}/samples", dependencies=[Depends(_worker)])
async def api_clip_samples(lid: int, request: Request):
    try:
        clips.samples_done(lid, await request.json())
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/clips/{lid}/failed", dependencies=[Depends(_worker)])
async def api_clip_failed(lid: int, request: Request):
    d = await request.json()
    clips.sample_failed(lid, str(d.get("reason") or "failed"), retry=bool(d.get("retry")))
    return {"ok": True}


@app.get("/api/clips/pages", dependencies=[Depends(_worker)])
def api_clip_pages():
    """Pages that must stay published (open leads). Everything else may come down."""
    from . import db
    rows = db.q("SELECT id, page_url, page_expires, stage, show, host, feed_url, episode_title, episode_url, shorts_recent "
                 "FROM clip_leads WHERE page_url IS NOT NULL")
    return [dict(r) for r in rows]
