"""CLI:  python -m creator_audit <command>

  serve        web/API server (uvicorn) on $PORT (default 8000)
  worker       audit job worker
  scheduler    daily scanner, outreach sender, follow-ups, outcome checks, weekly summary, purges
  all          serve + worker + scheduler in one process (local / always-on server)
  web          serve + worker (free host that sleeps when idle; scheduled work runs from `cron`)
  cron [MIN]   one scheduler pass, then work through queued jobs for up to MIN minutes (default 8).
               Run by the GitHub Action every few hours.
  scan [N]     run the outreach scanner once with N searches
  send         send due outreach emails now (ignores send hours)
  videos [N]        render up to N pending Premium video walkthroughs (needs ffmpeg + Kokoro voice)
  local-scan [N]    run the local business scanner once with N Places searches
  local-send        send due emails to local businesses now
  zoho-check        pitch mailbox check: Zoho SMTP + IMAP logins, inbox count (sends and reads nothing)
  shots-check       picture host check: deploy the probe file to Cloudflare Pages, see it served (sends nothing)
  ads-find          spec product ads: one find + read pass (counts only)
  ads-batch MIN N   spec product ads: read stores up to MIN minutes or until N proven plans wait (counts only)
  ads-details DIR ID...  full product data of planned ads, for the fact check
  ads-jobs DIR [N]  write N planned ads as job folders for trying a video maker by hand (uploads nothing)
  ads-render CMD [N]  run a video maker on N planned ads and host the results ("{job}" = the job folder)
  sample-csv PATH   write a fake YouTube Studio export for testing
  check             go-live check: every connection, OK / FIX per line (sends nothing)
"""
from __future__ import annotations

import os
import sys
import threading

from . import db, safelog


def main(argv: list[str]) -> None:
    safelog.setup()
    cmd = argv[0] if argv else "all"
    if cmd != "check":
        db.init()
    if cmd in ("serve", "all", "web"):
        import uvicorn
        if cmd in ("all", "web"):
            from .pipeline import worker_loop
            threading.Thread(target=worker_loop, daemon=True, name="worker").start()
        if cmd == "all":
            from .tasks import scheduler_loop
            threading.Thread(target=scheduler_loop, daemon=True, name="scheduler").start()
        uvicorn.run("creator_audit.app:app", host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", 8000)),
                    proxy_headers=True, forwarded_allow_ips="*")
    elif cmd == "cron":
        import time
        from .pipeline import process_one
        from .tasks import tick
        tick()
        deadline = time.time() + 60 * float(argv[1] if len(argv) > 1 else 8)
        n = 0
        while time.time() < deadline and process_one():
            n += 1
        print(f"cron: scheduler pass done, {n} job(s) processed")
        if os.environ.get("CRON_VIDEOS", "true").lower() == "true":
            from .video import process_due
            print(f"cron: {process_due()} video walkthrough(s) rendered")
    elif cmd == "worker":
        from .pipeline import worker_loop
        worker_loop()
    elif cmd == "scheduler":
        from .tasks import scheduler_loop
        scheduler_loop()
    elif cmd == "scan":
        from .outreach import daily_scan
        print(daily_scan(int(argv[1]) if len(argv) > 1 else None))
    elif cmd == "send":
        from .outreach import send_due
        print(send_due(ignore_hours=True))
    elif cmd == "videos":
        from .video import process_due
        print(process_due(int(argv[1]) if len(argv) > 1 else 5))
    elif cmd == "local-scan":
        from .local import daily_scan as local_scan
        print(local_scan(int(argv[1]) if len(argv) > 1 else None))
    elif cmd == "local-send":
        from .local import send_due as local_send
        print(local_send(ignore_hours=True))
    elif cmd == "shots-check":
        from .emailshots import check
        print(check())
    elif cmd == "zoho-check":
        from .replies import check as zoho_check
        print(zoho_check())
    elif cmd == "ads-find":
        from .adspec import find
        print(find())
    elif cmd == "ads-batch":
        from .adspec import batch
        print(batch(int(argv[1]), int(argv[2])))
    elif cmd == "ads-details":
        from .adspec import export_details
        print(f"{export_details(argv[1], [int(x) for x in argv[2:]])} product(s) read")
    elif cmd == "ads-jobs":
        from .adspec import export_jobs
        print(f"{len(export_jobs(argv[1], int(argv[2]) if len(argv) > 2 else 5))} job folder(s) written")
    elif cmd == "ads-render":
        from .adspec import render_pending
        print(render_pending(argv[1], int(argv[2]) if len(argv) > 2 else None))
    elif cmd == "igbot":
        from .igbot import run as igbot_run
        from .inbox import run as inbox_run
        print(igbot_run())
        print("replies:", inbox_run())  # Instagram answers from the businesses Nikko wrote to
    elif cmd == "check":
        from .golive import run
        sys.exit(run())
    elif cmd == "sample-csv":
        from .sample import write_sample
        print(write_sample(argv[1] if len(argv) > 1 else "sample_studio_export.csv"))
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
