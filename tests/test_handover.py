from datetime import timedelta

from app import db, handover
from app.db import Company, Escalation, Message, Thread, session
from app.timeutil import utcnow


def _thread(s, name, state="conversing"):
    c = Company(name=name, norm_name=name.lower(), icp_fit=True, shortlisted=True, status="qualified", evidence={})
    s.add(c); s.flush()
    t = Thread(company_id=c.id, subject=name, state=state, counters={}); s.add(t); s.flush()
    return t


def test_each_reply_lands_in_the_lane_the_engine_recorded():
    db.reset_db()
    t0 = utcnow() - timedelta(minutes=30)
    with session() as s:
        a, b, c = _thread(s, "Alone"), _thread(s, "Told"), _thread(s, "Stopped", "needs_human")
        for t, sub in ((a, "wants_call"), (b, "pricing"), (c, "unclear")):
            s.add(Message(thread_id=t.id, direction="in", label="interested", sub_intent=sub, confidence=.9, body="x", body_clean="x", processed=True, at=t0))
        s.add(Message(thread_id=a.id, direction="out", kind="slots", body="x", processed=True, at=t0 + timedelta(seconds=9)))
        s.add(Escalation(kind="pricing", reason="r", thread_id=b.id, at=t0 + timedelta(seconds=5)))
        s.add(Escalation(kind="ambiguous_reply", reason="r", thread_id=c.id, at=t0 + timedelta(seconds=5)))
        # a later, clear reply in the same conversation is judged on its own
        s.add(Message(thread_id=b.id, direction="in", label="interested", sub_intent="wants_call", confidence=.9, body="y", body_clean="y", processed=True, at=t0 + timedelta(minutes=5)))
        s.add(Message(thread_id=a.id, direction="in", label="interested", body="z", body_clean="z", processed=False, at=t0 + timedelta(minutes=6)))
    with session() as s:
        got = [(d["company"], d["lane"]) for d in handover.decisions(s)]
    assert got[:2] == [("Alone", "deciding"), ("Told", "alone")]
    assert sorted(got[2:]) == [("Alone", "alone"), ("Stopped", "stopped"), ("Told", "told")]


def test_every_alert_the_engine_can_raise_has_plain_words():
    import pathlib
    import re
    src = pathlib.Path("app/agent/engine.py").read_text()
    kinds = set(re.findall(r'escalate\("(\w+)"', src))
    assert kinds - set(handover.STOP) - set(handover.TELL) - handover.NOT_ABOUT_A_REPLY - {"send_failed"} == set()
