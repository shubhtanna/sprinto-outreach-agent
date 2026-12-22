"""Background threads: inbox poll (every few seconds), timers + watchdog, and the 8 AM weekday run."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import select

from app import pipeline
from app.agent import engine
from app.config import settings
from app.crm.crm import reconcile
from app.db import Company, Message, Thread, get_setting, session, set_setting
from app.events import escalate
from app.timeutil import to_ist, utcnow

log = logging.getLogger("worker")
_stop = threading.Event()


def _loop(name: str, every: float, fn) -> None:
    n = 0
    while not _stop.is_set():
        t0 = time.monotonic()
        try:
            fn(n)
        except Exception:                              # a loop must never die
            log.exception("%s loop error", name)
        n += 1
        _stop.wait(max(0.5, every - (time.monotonic() - t0)))


def _poll(n: int) -> None:
    if not get_setting("paused", False):
        engine.poll(deep=n % 12 == 11)


def watchdog() -> None:
    """A reply that has waited more than 2 minutes means something is wrong: tell a person, once."""
    with session() as s:
        rows = s.execute(select(Message.id, Message.thread_id, Company.name).join(Thread, Thread.id == Message.thread_id)
                         .join(Company, Company.id == Thread.company_id)
                         .where(Message.direction == "in", Message.processed.is_(False), Message.at < utcnow() - timedelta(minutes=2))).all()
    warned = get_setting("watchdog_warned", [])
    for mid, tid, name in rows:
        if mid not in warned:
            warned = [*warned, mid][-200:]
            set_setting("watchdog_warned", warned)
            escalate("unanswered", f"{name}'s reply has waited more than 2 minutes", thread_id=tid)


def _timers(n: int) -> None:
    engine.tick()
    watchdog()
    if n % 6 == 5:
        reconcile()


def _cron(_n: int) -> None:
    now = to_ist(utcnow())
    if now.weekday() < 5 and now.hour == settings.schedule_hour and get_setting("cron_day") != now.date().isoformat():
        set_setting("cron_day", now.date().isoformat())
        pipeline.start_async("cron")


def start() -> None:
    pipeline.recover_stuck_runs()
    if settings.worker_enabled:
        for name, every, fn in (("poll", settings.poll_seconds, _poll), ("timers", 10, _timers)):
            threading.Thread(target=_loop, args=(name, every, fn), daemon=True, name=name).start()
    if settings.schedule_enabled:
        threading.Thread(target=_loop, args=("cron", 30, _cron), daemon=True, name="cron").start()


def stop() -> None:
    _stop.set()
