"""A small controllable world: real agent code, fake mailbox, fake calendar, fixed clock."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from app import tools
from app.agent import engine as E
from app.booking.calendar import FakeCalendar, set_calendar
from app.db import Company, Contact, Draft, Escalation, Event, Meeting, Message, SlotOffer, Thread, session
from app.mail.provider import FakeProvider, set_provider
from app.research import evidence as EV
from app.timeutil import IST, as_utc, set_now

WED = datetime(2026, 12, 23, 10, 0, tzinfo=IST)


class World:
    def __init__(self, names=("Alphaflow",), now: datetime = WED, busy=None):
        E.BACKGROUND = False
        tools.SLEEP = lambda s: None
        tools.FAULTS.clear()
        set_now(now)
        self.mail, self.cal = FakeProvider(), FakeCalendar(busy)
        set_provider(self.mail)
        set_calendar(self.cal)
        self.t: dict[str, str] = {}
        for n in names:
            self.add(n)

    def add(self, name: str) -> str:
        ev = EV.new_map("Series B", f"{name} raises $20M Series B", "https://news.example/1")
        ev["b2b"] = {"value": True, "evidence": [{"text": "for finance teams", "url": "https://x.example"}]}
        with session() as s:
            c = Company(name=name, norm_name=name.lower(), domain=f"{name.lower()}.com", website=f"https://{name.lower()}.com", stage="Series B",
                        headline=f"{name} raises $20M Series B", icp_fit=True, shortlisted=True, status="qualified", evidence=ev, why_fit="Series B, no SOC 2 yet.")
            s.add(c)
            s.flush()
            ct = Contact(company_id=c.id, name="Priya Nair", first_name="Priya", title="Head of Compliance", tier=1, email="priya@x.example", source="Hunter")
            s.add(ct)
            s.flush()
            s.add(Draft(company_id=c.id, contact_id=ct.id, subject=f"{name} and SOC 2", body=f"I saw {name} raised a Series B. Would a 30-minute call be useful?"))
            cid = c.id
        t = E.send_first(cid, f"{name} and SOC 2", f"Hi Priya,\n\nI saw {name} raised a Series B. Would a 30-minute call be useful?\n\nBest,\nTest")
        self.t[name] = t.id
        return t.id

    def thread(self, name="Alphaflow") -> Thread:
        with session() as s:
            return s.get(Thread, self.t[name])

    def say(self, text: str, name="Alphaflow", **kw) -> str | None:
        """The prospect writes; the agent runs. Returns the agent's new email, or None if it stayed silent."""
        before = len(self.mail.sent)
        self.mail.receive(text, self.thread(name).gmail_thread_id, subject=f"Re: {name} and SOC 2", **kw)
        E.poll()
        gid = self.thread(name).gmail_thread_id       # a delayed answer to someone else may go out in the same pass
        new = [m for m in self.mail.sent[before:] if m["thread_id"] == gid]
        assert len(new) <= 1, f"{len(new)} emails for one reply"
        return new[0]["body"] if new else None

    def offers(self, name="Alphaflow"):
        with session() as s:
            return [as_utc(o.start) for o in s.scalars(select(SlotOffer).where(SlotOffer.thread_id == self.t[name], SlotOffer.status == "offered").order_by(SlotOffer.n))]

    def meeting(self, name="Alphaflow"):
        with session() as s:
            return s.scalar(select(Meeting).where(Meeting.thread_id == self.t[name], Meeting.status == "booked"))

    def last(self, name="Alphaflow") -> Message:
        with session() as s:
            return s.scalar(select(Message).where(Message.thread_id == self.t[name], Message.direction == "in").order_by(Message.id.desc()))

    def kinds(self) -> list[str]:
        with session() as s:
            return [e.kind for e in s.scalars(select(Event).order_by(Event.id))]

    def escalations(self) -> list[str]:
        with session() as s:
            return [e.kind for e in s.scalars(select(Escalation).order_by(Escalation.id))]
