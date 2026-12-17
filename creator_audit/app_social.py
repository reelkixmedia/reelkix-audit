"""Routes for the messages Nikko sends by hand (social.py): /admin/messages, behind the same login as the other admin pages."""
from __future__ import annotations

from urllib.parse import quote

from fastapi import Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse

from . import config, inbox, social
from .app import admin, app, msg, page


def _lane(lane: str) -> str:
    return lane if lane in social.LANES else ""


@app.get("/admin/messages", response_class=HTMLResponse, dependencies=[Depends(admin)])
def admin_messages(lane: str = "", tab: str = "write", note: str = "", at: str = ""):
    held = social.held()
    today = social.sent_today()
    tab = tab if tab in ("sent", "replies") else "write"
    convs = inbox.threads()
    return page("admin_messages.html", tab=tab, lane=_lane(lane), held=held, convs=convs, connected=inbox.ready(),
                waiting=sum(t["waiting"] for t in convs),
                items=[] if held or tab != "write" else social.plan(_lane(lane), today),
                sent=social.sent_list() if tab == "sent" else [], stats=social.stats(), today=today,
                platforms=social.PLATFORMS, lanes=social.LANES, results=social.RESULTS, cfg=config, note=note[:200], at=str(at))


@app.post("/admin/messages/{lid}/sent", dependencies=[Depends(admin)])
def admin_message_sent(lid: int, via: str = Form(""), body: str = Form(""), lane: str = Form("")):
    try:
        social.mark_sent(lid, via, body.replace("\r\n", "\n"))
    except ValueError as e:
        return msg("Couldn't save", str(e), 400)
    return RedirectResponse(f"/admin/messages?lane={_lane(lane)}#list", status_code=303)  # straight to the next one


@app.post("/admin/messages/{lid}/site", dependencies=[Depends(admin)])
def admin_message_site(lid: int, lane: str = Form("")):
    try:
        social.make_site(lid)
    except ValueError as e:
        return RedirectResponse(f"/admin/messages?lane={_lane(lane)}&note={quote(str(e))}&at={lid}#l{lid}", status_code=303)
    return RedirectResponse(f"/admin/messages?lane={_lane(lane)}#l{lid}", status_code=303)


@app.post("/admin/messages/replies/{thread}", dependencies=[Depends(admin)])
def admin_message_answer(thread: str, body: str = Form("")):
    try:
        how = inbox.answer(thread, body)
    except ValueError as e:
        return RedirectResponse(f"/admin/messages?tab=replies&note={quote(str(e))}&at={quote(thread)}#t{quote(thread)}", status_code=303)
    note = "" if how == "sent" else quote("Saved. It goes out within about 10 minutes.")
    return RedirectResponse(f"/admin/messages?tab=replies&note={note}&at={quote(thread)}#t{quote(thread)}", status_code=303)


@app.post("/admin/messages/{lid}/mark", dependencies=[Depends(admin)])
def admin_message_mark(lid: int, status: str = Form(...), lane: str = Form(""), tab: str = Form("write")):
    try:
        social.mark(lid, status)
    except ValueError as e:
        return msg("Couldn't save", str(e), 400)
    return RedirectResponse(f"/admin/messages?lane={_lane(lane)}" + (f"&tab={tab}" if tab in ("sent", "replies") else "#list"), status_code=303)
