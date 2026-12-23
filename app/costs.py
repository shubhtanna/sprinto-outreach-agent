"""What every paid call costs. One row per call, priced when shown, so a corrected price also corrects the past.

List prices, checked 23 Dec 2026:
  gpt-6.3-astra            OpenAI's own pricing page
  gpt-5.4-mini, gpt-4.1    several price trackers that agree with each other
  Serper                   smallest pack, $50 for 50,000 searches
  Hunter                   Starter, $49 a month for 2,000 credits; one search returns up to 10 people = 1 credit
Gmail and Calendar are free. Hosting is a monthly bill, not part of a run. Free credits make the real bill lower."""
from __future__ import annotations

from sqlalchemy import func, select

from app.config import settings
from app.db import Company, Meeting, Run, Thread, Usage, session
from app.timeutil import as_utc

PER_M = {"gpt-6.3-astra": (8.00, 0.40, 40.00), "gpt-5.4-mini": (0.75, 0.075, 4.50), "gpt-4.1": (2.00, 0.50, 8.00)}   # input, cached input, output
PER_UNIT = {"serper": 50 / 50_000, "hunter": 49 / 2_000}
STEP = {"stage1": "Find", "same_company": "Find", "serper": "Research", "page": "Research", "hunter": "Contacts", "draft": "Write emails",
        "classify": "Replies", "reply": "Replies", "judge_label": "Replies", "edit_judge": "Learning", "rules": "Learning"}


def record(service: str, task: str, tokens_in: int = 0, tokens_cached: int = 0, tokens_out: int = 0) -> None:
    """Never allowed to disturb the work it measures."""
    try:
        with session() as s:
            s.add(Usage(service=service, task=task, tokens_in=tokens_in, tokens_cached=tokens_cached, tokens_out=tokens_out))
    except Exception:  # noqa: BLE001
        pass


def usd(service: str, calls: int, tin: int, cached: int, out: int) -> float | None:
    if service in PER_UNIT:
        return calls * PER_UNIT[service]
    if service not in PER_M:
        return None                                    # unknown model: say so, never guess
    pi, pc, po = PER_M[service]
    return ((tin - cached) * pi + cached * pc + out * po) / 1e6


def last_id() -> int:
    with session() as s:
        return s.scalar(select(func.max(Usage.id))) or 0


def summary(after_id: int = 0) -> dict:
    with session() as s:
        rows = s.execute(select(Usage.service, Usage.task, func.count(), func.sum(Usage.tokens_in), func.sum(Usage.tokens_cached), func.sum(Usage.tokens_out))
                         .where(Usage.id > after_id).group_by(Usage.service, Usage.task)).all()
        n = lambda q: s.scalar(q) or 0                      # noqa: E731
        fits = n(select(func.count()).select_from(Company).where(Company.icp_fit.is_(True)))
        talks = n(select(func.count(func.distinct(Thread.id))).where(Thread.label.is_not(None)))
        meetings = n(select(func.count()).select_from(Meeting).where(Meeting.status == "booked"))
        first, run_end = s.scalar(select(func.min(Usage.at))), s.scalar(select(func.min(Run.finished_at)))
    steps: dict[str, float] = {}
    services: dict[str, dict] = {}
    unpriced = set()
    for service, task, calls, tin, cached, out in rows:
        c = usd(service, calls, int(tin or 0), int(cached or 0), int(out or 0))
        if c is None:
            unpriced.add(service)
        inr = (c or 0) * settings.usd_inr
        steps[STEP.get(task, "Other")] = steps.get(STEP.get(task, "Other"), 0) + inr
        v = services.setdefault(service, {"service": service, "calls": 0, "inr": 0.0})
        v["calls"] += calls
        v["inr"] += inr
    total = sum(steps.values())
    replies = steps.get("Replies", 0)
    whole = bool(first) and (run_end is None or as_utc(first) <= as_utc(run_end))   # counting began before the first run ended
    return {"total": round(total, 2), "steps": [{"step": k, "inr": round(v, 2)} for k, v in sorted(steps.items(), key=lambda x: -x[1])],
            "services": [{**v, "inr": round(v["inr"], 2)} for v in sorted(services.values(), key=lambda x: -x["inr"])],
            "per_fit": round((total - replies) / fits, 2) if whole and fits else None, "per_conversation": round(replies / talks, 2) if whole and talks else None,
            "per_meeting": round(total / meetings, 2) if whole and meetings else None,
            "whole": whole, "unpriced": sorted(unpriced), "usd_inr": settings.usd_inr}
