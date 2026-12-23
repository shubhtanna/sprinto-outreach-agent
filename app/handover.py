"""Who dealt with each reply: the agent alone, the agent plus a heads-up to a person, or a person.

Nothing is decided here. It reads back what the engine recorded (escalations and emails), so the Live page can show it."""
from __future__ import annotations

import re

from sqlalchemy import select

from app.db import Company, Escalation, Event, Message, Thread
from app.timeutil import as_utc

STOP = {"ambiguous_reply": "Could mean yes or no", "personal_hardship": "Something personal", "turn_limit": "Too many emails without a booking",
        "after_call": "The call has already happened", "cancelled": "They cancelled the call", "referral": "They named someone else to contact",
        "reply_after_opt_out": "They wrote again after opting out", "agent_error": "The agent failed three times", "no_slots": "No free time to offer"}
TELL = {"pricing": "Asked about pricing", "security_docs": "Asked for security documents", "asks_if_bot": "Asked if this is a bot",
        "prompt_injection": "Tried to give the agent orders", "legal": "Mentioned legal action", "hostile": "Hostile reply",
        "unanswered_question": "Not covered by the approved facts", "label_disagreement": "Two AI models read it differently",
        "repeat_objection": "Same objection twice", "urgent_call": "Urgent, close to the call", "unknown_call": "Mentions a call that isn't booked",
        "less_time": "Has less time for the call", "extra_attendee": "Bringing someone to the call", "call_format": "Wants another call format",
        "running_late": "Running late"}
NOT_ABOUT_A_REPLY = {"silent_after_slots", "unanswered", "bounce", "unmatched_reply"}
DID = {"confirmation": "Confirmed the call", "slots": "Offered free times", "answer": "Answered from approved facts", "clarify": "Asked which time they meant",
       "gentle": "Sent one short, polite line", "sorry": "Sent one kind line", "closing": "Closed politely", "referral": "Thanked them",
       "holding": "Said it will come back to them", "link": "Sent the call link again", "cancelled": "Cancelled the call"}


def decisions(s) -> list[dict]:
    """Newest first, one per reply the agent has read."""
    msgs: dict[str, list] = {}
    for m in s.scalars(select(Message).order_by(Message.at, Message.id)):
        msgs.setdefault(m.thread_id, []).append(m)
    esc: dict[str, list] = {}
    for e in s.scalars(select(Escalation).where(Escalation.thread_id.is_not(None)).order_by(Escalation.id)):
        esc.setdefault(e.thread_id, []).append(e)
    quiet: dict[str, list] = {}
    for e in s.scalars(select(Event).where(Event.kind == "silent", Event.thread_id.is_not(None)).order_by(Event.id)):
        quiet.setdefault(e.thread_id, []).append(e)
    out = []
    for t, name in s.execute(select(Thread, Company.name).join(Company, Company.id == Thread.company_id)).all():
        ms = msgs.get(t.id, [])
        read = [m for m in ms if m.direction == "in" and m.label]
        for i, m in enumerate(read):
            start, end = as_utc(m.at), as_utc(read[i + 1].at) if i + 1 < len(read) else None
            during = lambda at: as_utc(at) >= start and (end is None or as_utc(at) < end)      # noqa: E731
            kinds = [e.kind for e in esc.get(t.id, []) if e.kind not in NOT_ABOUT_A_REPLY and during(e.at)]
            sent = next((x for x in ms if x.direction == "out" and during(x.at)), None)
            stop = next((k for k in kinds if k in STOP), None)
            if end is None and (t.state == "needs_human" or t.owner == "human") and not stop:
                stop = "person"
            tell = [TELL.get(k, "Something went wrong with a tool") for k in kinds if k not in STOP]
            if not m.processed:
                lane, why = "deciding", "Reading it now"
            elif stop:
                lane, why = "stopped", STOP.get(stop, "A person has this conversation")
            elif tell:
                lane, why = "told", tell[0]
            else:
                lane, why = "alone", f"{round(m.confidence * 100)}% sure of the meaning" if m.confidence else "Clear meaning"
            hush = next((re.sub(r"^.*?\((.*)\)$", r"\1", e.message) for e in quiet.get(t.id, []) if during(e.at)), None)
            did = "" if lane == "deciding" else DID.get(sent.kind, "Replied") if sent else f"No reply: {hush}" if hush else "No reply sent"
            if sent and sent.kind == "answer" and "unanswered_question" in kinds:
                did = "Answered what the approved facts cover"
            out.append({"thread_id": t.id, "company": name, "said": (m.evidence_quote or m.body_clean or "")[:140], "lane": lane, "why": why,
                        "did": did,
                        "at": start.isoformat()})
    return sorted(out, key=lambda d: d["at"], reverse=True)
