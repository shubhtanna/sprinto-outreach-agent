"""Action log. Every decision (including deliberate silence) is written here; the Live page streams it."""
from __future__ import annotations

import logging

from app.db import Event, Escalation, session

log = logging.getLogger("agent")


def emit(kind: str, message: str, *, company_id: int | None = None, thread_id: str | None = None,
         **data) -> None:
    log.info("[%s] %s", kind, message)
    try:
        with session() as s:
            s.add(Event(kind=kind, message=message, company_id=company_id, thread_id=thread_id, data=data))
    except Exception:  # logging must never break the pipeline
        log.exception("could not write event")


def escalate(kind: str, reason: str, *, thread_id: str | None = None, company_id: int | None = None,
             suggestion: str | None = None) -> int:
    """Hand something to a human. Shows on the Live page in the same cycle."""
    with session() as s:
        e = Escalation(kind=kind, reason=reason, thread_id=thread_id, company_id=company_id,
                       suggestion=suggestion)
        s.add(e)
        s.flush()
        eid = e.id
    emit("escalated", f"Human alerted: {reason}", company_id=company_id, thread_id=thread_id,
         escalation_id=eid, escalation_kind=kind)
    return eid
