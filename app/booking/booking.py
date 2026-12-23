"""Offer, book, move and cancel calls. One global lock + a fresh calendar read right before booking = no double booking."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select

from app.booking import slots as S
from app.booking.calendar import calendar, event_id
from app.constants import CALL_MINUTES, RECIPIENT
from app.crm.crm import update_crm
from app.db import Company, Meeting, SlotOffer, Thread, session
from app.events import emit
from app.timeutil import as_utc, fmt_ist, utcnow
from app.tools import call_tool

HOLD = timedelta(hours=48)
_book_lock = threading.RLock()


class CalendarDown(Exception):
    pass


def busy_for(thread_id: str, company_id: int | None = None, ignore_meeting: int | None = None) -> S.Busy:
    """Calendar events + booked meetings + times currently offered to OTHER prospects."""
    now = utcnow()
    res = call_tool("check_calendar", lambda: calendar().busy(now, now + timedelta(days=62)), thread_id=thread_id, company_id=company_id)
    if not res.ok:
        raise CalendarDown(res.status)
    busy = [(as_utc(a), as_utc(b)) for a, b in res.value]
    with session() as s:
        ms = s.scalars(select(Meeting).where(Meeting.status == "booked")).all()
        offers = s.scalars(select(SlotOffer).where(SlotOffer.status == "offered", SlotOffer.thread_id != thread_id)).all()
    if ignore_meeting:
        own = next((m for m in ms if m.id == ignore_meeting), None)
        if own:                                       # moving a call: its own current time doesn't block it
            busy = [b for b in busy if b != (as_utc(own.start), as_utc(own.end))]
    busy += [(as_utc(m.start), as_utc(m.end)) for m in ms if m.id != ignore_meeting]
    busy += [(as_utc(o.start), as_utc(o.end)) for o in offers if as_utc(o.created_at) + HOLD > now and as_utc(o.start) > now]
    return busy


def current_offer(thread_id: str) -> list[tuple[int, datetime]]:
    with session() as s:
        rows = s.scalars(select(SlotOffer).where(SlotOffer.thread_id == thread_id, SlotOffer.status == "offered").order_by(SlotOffer.n)).all()
    return [(r.n, as_utc(r.start)) for r in rows]


def release(thread_id: str) -> None:
    with session() as s:
        for o in s.scalars(select(SlotOffer).where(SlotOffer.thread_id == thread_id, SlotOffer.status == "offered")).all():
            o.status = "released"


def offer(thread_id: str, company_id: int, want: S.Want | None = None, ignore_meeting: int | None = None) -> list[datetime]:
    """Pick slots and hold them for this thread. Raises CalendarDown if the calendar can't be read."""
    with _book_lock:
        starts = S.choose(busy_for(thread_id, company_id, ignore_meeting), want)
        release(thread_id)
        with session() as s:
            for i, st in enumerate(starts, 1):
                s.add(SlotOffer(thread_id=thread_id, n=i, start=st, end=st + S.DUR))
    if starts:
        emit("slots_offered", f"Picked {len(starts)} free times: " + "; ".join(fmt_ist(x) for x in starts),
             thread_id=thread_id, company_id=company_id, slots=[x.isoformat() for x in starts])
    return starts


@dataclass
class Booked:
    status: str                              # booked | moved | invalid | aborted | escalated | calendar_down
    start: datetime | None = None
    link: str | None = None
    why: str | None = None
    crm_ok: bool = True
    alternatives: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("booked", "moved")


def current_meeting(thread_id: str) -> Meeting | None:
    with session() as s:
        return s.scalar(select(Meeting).where(Meeting.thread_id == thread_id, Meeting.status == "booked").order_by(Meeting.id.desc()))


def book(thread_id: str, start: datetime, notice: int | None = None) -> Booked:
    start = as_utc(start)
    with session() as s:
        t = s.get(Thread, thread_id)
        company = s.get(Company, t.company_id)
    with _book_lock:
        existing = current_meeting(thread_id)
        if existing and as_utc(existing.start) == start:
            return Booked("booked", start, existing.link)
        try:
            why = S.problem(start, busy_for(thread_id, company.id, existing.id if existing else None), notice=notice)
        except CalendarDown as e:
            return Booked("calendar_down", why=str(e))
        if why:
            return Booked("invalid", why=why)
        if existing:
            res = call_tool("book_meeting", lambda: calendar().move(existing.event_id, start), thread_id=thread_id,
                            company_id=company.id, context={"move": True})
        else:
            with session() as s:
                n = len(s.scalars(select(Meeting).where(Meeting.thread_id == thread_id)).all())
            res = call_tool("book_meeting", lambda: calendar().book(
                event_id(thread_id, start, n), start, f"Sprinto intro: {company.name}",
                f"{CALL_MINUTES}-minute intro call about {company.name}'s compliance work."), thread_id=thread_id, company_id=company.id)
        if not res.ok:
            return Booked(res.status, why=res.error)
        with session() as s:
            if existing:
                m = s.get(Meeting, existing.id)
                m.start, m.end = start, start + S.DUR
                link = m.link
            else:
                link = res.value.get("link")
                s.add(Meeting(thread_id=thread_id, company_id=company.id, start=start, end=start + S.DUR, event_id=res.value["id"],
                              link=link, attendee=RECIPIENT, invite_status="sent"))
        release(thread_id)
    verb = "Moved" if existing else "Booked"
    emit("meeting_booked", f"{verb} {company.name} for {fmt_ist(start)}, invite sent", thread_id=thread_id, company_id=company.id)
    crm = update_crm(company.id, "Call booked", f"{verb} call: {fmt_ist(start)}", thread_id=thread_id, post_commit=True)
    return Booked("moved" if existing else "booked", start, link, crm_ok=crm.ok)


def cancel(thread_id: str) -> bool:
    m = current_meeting(thread_id)
    if not m:
        return False
    res = call_tool("book_meeting", lambda: calendar().cancel(m.event_id), thread_id=thread_id, company_id=m.company_id,
                    context={"cancel": True})
    if not res.ok:
        return False
    with session() as s:
        s.get(Meeting, m.id).status = "cancelled"
    emit("meeting_cancelled", f"Cancelled the call on {fmt_ist(m.start)}", thread_id=thread_id, company_id=m.company_id)
    return True
