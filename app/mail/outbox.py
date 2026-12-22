"""Exactly-once sending. A row with a unique step_key is committed BEFORE the provider is called, so a double click,
a retry, a crash or a second worker cannot send the same step twice."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.constants import RECIPIENT
from app.db import Outbox, get_setting, session
from app.mail.provider import Sent, provider
from app.timeutil import utcnow
from app.tools import call_tool


@dataclass
class Delivery:
    status: str                      # sent | already_sent | in_progress | paused | skipped | aborted | unknown
    sent: Sent | None = None
    error: str | None = None
    temporary: bool = False          # nothing was sent and trying again later makes sense

    @property
    def ok(self) -> bool:
        return self.status in ("sent", "already_sent")


def deliver(step_key: str, kind: str, subject: str, body: str, *, thread_id: str | None = None,
            gmail_thread_id: str | None = None, in_reply_to: str | None = None, company_id: int | None = None) -> Delivery:
    if get_setting("paused", False):
        return Delivery("paused", error="Sending is paused")
    recovering = False
    try:
        with session() as s:
            s.add(Outbox(step_key=step_key, thread_id=thread_id, kind=kind, to_email=RECIPIENT, subject=subject, body=body,
                         in_reply_to=in_reply_to, gmail_thread_id=gmail_thread_id, status="sending"))
    except IntegrityError:
        with session() as s:
            row = s.scalar(select(Outbox).where(Outbox.step_key == step_key))
            if row.status == "sent":
                return Delivery("already_sent", Sent(row.provider_message_id, row.gmail_thread_id or "", None))
            if row.status == "sending" and (utcnow() - _utc(row.created_at)).total_seconds() < 180:
                return Delivery("in_progress", error="This email is already being sent")
            # failed earlier, or the process died mid-send: claim the row atomically, then check Sent before resending
            claimed = s.execute(update(Outbox).where(Outbox.id == row.id, Outbox.attempts == row.attempts)
                                .values(status="sending", attempts=row.attempts + 1, created_at=utcnow())).rowcount
            if not claimed:
                return Delivery("in_progress", error="This email is already being sent")
            subject, body, recovering = row.subject, row.body, True

    def go():
        if recovering:
            found = provider().find_sent(subject, body)
            if found:
                return found
        return provider().send(subject, body, thread_id=gmail_thread_id, in_reply_to=in_reply_to)

    res = call_tool("send_email", go, context={"step_key": step_key}, thread_id=thread_id, company_id=company_id)
    with session() as s:
        row = s.scalar(select(Outbox).where(Outbox.step_key == step_key))
        row.error = res.error
        if res.ok:
            row.status, row.provider_message_id, row.gmail_thread_id = "sent", res.value.provider_id, res.value.thread_id
            row.sent_at = utcnow()
        else:
            row.status = {"skipped": "skipped", "unknown": "send_unknown"}.get(res.status, "failed")
    return Delivery("sent" if res.ok else res.status, res.value, res.error, temporary=res.error_type == "transient")


def _utc(dt):
    from app.timeutil import as_utc
    return as_utc(dt)
