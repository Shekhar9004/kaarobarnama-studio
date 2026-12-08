"""Desktop worker: imports the inbox at startup, then runs queued jobs.

Run with:  python -m studio.worker
"""
from __future__ import annotations

import logging
import socket
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .config import get_settings
from .db import make_engine, make_session_factory, session_scope
from .inbox import import_day
from .jobs import Handler, enqueue, run_one
from .logging_setup import setup_logging

log = logging.getLogger("studio.worker")


def handlers() -> dict[str, Handler]:
    # Real handlers (voice, render, upload) are registered in later phases.
    return {}


def main() -> None:  # pragma: no cover - process entry point
    s = get_settings()
    setup_logging(s.log_dir)
    factory = make_session_factory(make_engine(s.database_url))
    worker_id = f"{socket.gethostname()}-{int(time.time())}"
    today = datetime.now(ZoneInfo(s.timezone)).date()
    with session_scope(factory) as session:
        counts = import_day(session, s.inbox_repo_dir, today)
        log.info("inbox import for %s: %s", today, counts)
    log.info("worker %s started; publishing_enabled=%s", worker_id, s.publishing_enabled)
    hs = handlers()
    while True:
        with session_scope(factory) as session:
            job = run_one(session, hs, worker_id)
        if job is None:
            time.sleep(10)


if __name__ == "__main__":  # pragma: no cover
    main()
