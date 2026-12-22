"""CRM: one record per company, with stage and notes. A failure right after a booking is escalated in the same cycle,
because the meeting exists but the CRM doesn't know; a background pass then repairs the record."""
from __future__ import annotations

from sqlalchemy import select

from app.db import Company, CrmRecord, Meeting, session
from app.timeutil import fmt_ist, utcnow
from app.tools import ToolResult, call_tool

STAGES = ("New lead", "Emailed", "Replied", "Interested", "Call booked", "Needs a person", "Closed - not interested",
          "Closed - no response", "Do not contact")


def _write(company_id: int, stage: str, note: str) -> None:
    with session() as s:
        r = s.scalar(select(CrmRecord).where(CrmRecord.company_id == company_id))
        if r is None:
            r = CrmRecord(company_id=company_id, notes=[])
            s.add(r)
        if note and (not r.notes or r.notes[-1].get("text") != note):
            r.notes = [*(r.notes or []), {"at": utcnow().isoformat(), "text": note}][-30:]
        r.stage = r.synced_stage = stage
        r.updated_at = utcnow()


def update_crm(company_id: int, stage: str, note: str = "", *, thread_id: str | None = None,
               post_commit: bool = False) -> ToolResult:
    assert stage in STAGES, stage
    return call_tool("update_crm", lambda: _write(company_id, stage, note), context={"stage": stage},
                     thread_id=thread_id, company_id=company_id, post_commit=post_commit)


def reconcile() -> int:
    """Repair companies whose meeting is booked but whose CRM stage doesn't say so."""
    fixed = 0
    with session() as s:
        rows = s.execute(select(Meeting, Company).join(Company, Company.id == Meeting.company_id).where(Meeting.status == "booked")).all()
        stages = {r.company_id: r.stage for r in s.scalars(select(CrmRecord)).all()}
    for m, c in rows:
        if stages.get(c.id) != "Call booked":
            fixed += update_crm(c.id, "Call booked", f"Call booked for {fmt_ist(m.start)} (repaired)", thread_id=m.thread_id).ok
    return fixed
