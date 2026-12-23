"""HTTP API + the Live page. No login (Demo Day rule), so nothing here can reveal a secret or change the recipient;
write requests need a custom header, which other websites cannot send from a visitor's browser."""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text as sql

from app import handover, llm, pipeline, worker
from app.agent import engine
from app.config import ROOT, settings
from app.constants import RECIPIENT
from app.db import (Company, Contact, CrmRecord, Draft, Escalation, Event, LearningPair, Meeting, Message, Run, StyleRule, Thread, ToolCall,
                    get_setting, init_db, reset_if_asked, session, set_setting)
from app.drafting import drafter
from app.events import emit
from app.icp import decide as icp
from app.learning import memory
from app.mail.provider import provider
from app.research.evidence import size_label
from app.timeutil import fmt_ist, to_ist

HOSTED = bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RENDER"))
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_app):
    init_db()
    reset_if_asked()
    pipeline.recheck()
    if settings.serper_api_key and HOSTED:
        threading.Thread(target=pipeline.recheck_certificates, daemon=True).start()
    worker.start()
    yield
    worker.stop()


app = FastAPI(title="Sprinto outreach agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(req: Request, call_next):
    if req.method not in ("GET", "HEAD") and req.headers.get("x-app") != "live":
        return JSONResponse({"detail": "Missing x-app header"}, 403)
    r = await call_next(req)
    r.headers["X-Robots-Tag"] = "noindex, nofollow"         # contact names should not end up in search engines
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
    return r


@app.exception_handler(engine.SendRefused)
async def refused(_req, e):
    return JSONResponse({"detail": str(e)}, 409)


@app.get("/")
def home():
    return FileResponse(STATIC / "live.html")


@app.get("/static/{name}")
def static(name: str):
    p = STATIC / Path(name).name
    if not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "no-cache"})


@app.api_route("/healthz", methods=["GET", "HEAD"])
def healthz():
    with session() as s:
        s.execute(sql("select 1"))
    return {"ok": True, "mail": provider().ready() or "ready", "llm": "ready" if llm.enabled() else "not configured"}


# --------------------------------------------------------------------------- snapshot + stream

def _clock(dt) -> str:
    return to_ist(dt).strftime("%H:%M:%S")


def _chips(c: Company) -> list[str]:
    ev = c.evidence or {}
    found = icp.signs(ev) if ev.get("certified") else []
    roles = (ev.get("compliance_hiring") or {}).get("roles") or (ev.get("security_hiring") or {}).get("roles")
    out = ["Found on second look" if "second_look" in (c.flags or []) else None, c.stage, size_label(ev) if ev.get("size") else None, f"Hiring: {roles[0][:40]}" if roles else None,
           "Sells to enterprises" if "enterprise_focus" in found else None, *[a.split(" (")[0] for a in (ev.get("regulated_data") or {}).get("areas", [])[:1] if "regulated_data" in found],
           "Certification in progress" if (ev.get("certified") or {}).get("status") == "in_progress" else "No SOC 2 found"]
    return [x for x in out if x]


def snapshot() -> dict:
    with session() as s:
        n = lambda q: s.scalar(q) or 0                      # noqa: E731
        fits = s.scalars(select(Company).where(Company.icp_fit.is_(True)).order_by(Company.score.desc(), Company.id).limit(40)).all()
        fits = sorted(fits, key=lambda c: "please_check" in (c.flags or []))          # strong fits first, each group by score
        maybe = s.scalars(select(Company).where(Company.status == "manual_review", Company.icp_fit.is_(False)).order_by(Company.score.desc(), Company.id).limit(12)).all()
        ids = [c.id for c in fits]
        contacts = {c.company_id: c for c in s.scalars(select(Contact).where(Contact.company_id.in_(ids), Contact.primary.is_(True)).order_by(Contact.id))}
        drafts = {d.company_id: d for d in s.scalars(select(Draft).where(Draft.company_id.in_(ids)).order_by(Draft.version))}
        rows = s.execute(select(Thread, Company.name, Contact.name).join(Company, Company.id == Thread.company_id)
                         .outerjoin(Contact, Contact.id == Thread.contact_id).order_by(Thread.created_at)).all()
        threads = {t.company_id: t for t, _, _ in rows}
        counts = dict(s.execute(select(Message.thread_id, func.count()).group_by(Message.thread_id)).all())
        run = s.scalar(select(Run).order_by(Run.id.desc()))
        labelled = s.scalars(select(Message).where(Message.disagreement.is_not(None)).order_by(Message.id)).all()
        names = {t.id: nm for t, nm, _ in rows}
        latency = s.scalar(select(func.avg(Message.reply_latency_s)).where(Message.reply_latency_s.is_not(None)))
        meetings = s.execute(select(Meeting, Company.name).join(Company, Company.id == Meeting.company_id)
                             .where(Meeting.status == "booked").order_by(Meeting.start)).all()
        esc = s.scalars(select(Escalation).where(Escalation.status == "open").order_by((Escalation.kind == "urgent_call").desc(), Escalation.id.desc()).limit(30)).all()
        log = s.scalars(select(Event).where(Event.kind.not_in(["source"])).order_by(Event.id.desc()).limit(80)).all()
        counters = {
            "shortlisted": n(select(func.count()).select_from(Company).where(Company.shortlisted.is_(True))),
            "icp_fit": n(select(func.count()).select_from(Company).where(Company.icp_fit.is_(True))),
            "emails_sent": n(select(func.count()).select_from(Message).where(Message.direction == "out")),
            "replies": n(select(func.count()).select_from(Message).where(Message.direction == "in")),
            "meetings": len(meetings), "avg_reply_s": round(latency, 1) if latency is not None else None}
        again = [(f, bool(icp.moments(e))) for (f, e) in s.execute(select(Company.icp_fit, Company.evidence)) if (e or {}).get("second_look")]
        companies = []
        for c in fits:
            ct, d, t = contacts.get(c.id), drafts.get(c.id), threads.get(c.id)
            companies.append({
                "id": c.id, "name": c.name, "website": c.website, "why": c.why_fit, "sources": (c.evidence or {}).get("sources", []), "score": c.score, "label": "Accepted by you" if "accepted_by_you" in (c.flags or []) else "Please check" if "please_check" in (c.flags or []) else "Strong fit", "signs": len(icp.signs(c.evidence)), "extra": len(icp.moments(c.evidence)),
                "one_liner": c.one_liner or (c.evidence or {}).get("one_liner"), "chips": _chips(c), "reasoning": c.reasoning, "flags": c.flags, "stage": c.stage,
                "contact": {"name": ct.name, "title": ct.title, "email": ct.email} if ct else None, "thread_id": t.id if t else None,
                "draft": {"id": d.id, "subject": d.subject, "text": engine.full_text(d, ct), "status": d.status, "problems": d.problems,
                          "source": d.source, "claims": [k for k in d.claims if k.get("quote")], "learned_from": len(d.learned_from or [])} if d else None})
        return {
            "student": settings.student_name.title() if settings.student_name.isupper() else settings.student_name, "sender": settings.sender_email or "(Gmail not connected)", "recipient": RECIPIENT,
            "setup": [m for m in ("PRACTICE MODE: websites, mailbox and prospects are simulated" if provider().name == "fake" else None, provider().ready(), None if llm.enabled() else "AI model not connected: templates and keyword rules are in use",
                                  None if settings.hunter_api_key else "Hunter is not connected: contacts come only from company websites and search",
                                  "No DATABASE_URL: data will be lost at the next deploy" if HOSTED and settings.database_url.startswith("sqlite") else None) if m],
            "paused": bool(get_setting("paused", False)), "running": pipeline.is_running(),
            "run": {"status": run.status, "stats": {k: v for k, v in (run.stats or {}).items() if k != "cost_inr"}, "error": run.error} if run else None,
            "decisions": handover.decisions(s), "counters": counters, "second_look": {"checked": len(again), "found": sum(m for _, m in again), "saved": sum(bool(f and m) for f, m in again)}, "companies": companies,
            "maybe": [{"id": c.id, "name": c.name, "one_liner": c.one_liner or (c.evidence or {}).get("one_liner") or "", "why": f"{ {icp.REASON_SIZE: 'Team size is far from 50-200', icp.REASON_STAGE: 'Funding is outside Series A to C'}.get(c.reason, c.reason)}, but it has {len(icp.signs(c.evidence)) + len(icp.moments(c.evidence))} proven reasons to buy" if c.reason else "Not clear if it sells software to businesses", "signs": len(icp.signs(c.evidence)), "extra": len(icp.moments(c.evidence))} for c in maybe],
            "threads": [{"id": t.id, "company": nm, "contact": cn, "label": t.label, "state": t.state, "owner": t.owner, "emails": counts.get(t.id, 0)}
                        for t, nm, cn in rows],
            "log": [{"at": _clock(e.at), "kind": e.kind, "text": e.message} for e in log],
            "meetings": [{"company": nm, "when": fmt_ist(m.start).replace(" IST", ""), "invite": m.invite_status, "link": m.link} for m, nm in meetings],
            "disagreement": [{"n": i, "score": m.disagreement, "company": names.get(m.thread_id), "agent": m.label, "judge": m.judge_label}
                             for i, m in enumerate(labelled, 1)],
            "edits": memory.trend(),
            "escalations": [{"id": e.id, "kind": e.kind, "text": e.reason, "thread_id": e.thread_id, "suggestion": e.suggestion, "at": _clock(e.at)} for e in esc]}


_cache = {"v": None, "at": 0.0, "body": ""}


def _version() -> str:
    with session() as s:
        return f"{s.scalar(select(func.max(Event.id)))}:{pipeline.is_running()}"


def _body() -> str:
    v = _version()
    if v != _cache["v"] or time.monotonic() - _cache["at"] > 10:
        _cache.update(v=v, at=time.monotonic(), body=json.dumps(snapshot(), default=str))
    return _cache["body"]


@app.get("/api/state")
def state():
    return JSONResponse(json.loads(_body()))


@app.get("/api/stream")
async def stream(req: Request):
    async def gen():
        last, beat = None, time.monotonic()
        while not await req.is_disconnected():
            try:
                body = await asyncio.to_thread(_body)
            except Exception:
                body = last                                  # a database blip must not drop the page
            if body and body != last:
                last, beat = body, time.monotonic()
                yield f"data: {body}\n\n"
            elif time.monotonic() - beat > 15:
                beat = time.monotonic()
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.6)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --------------------------------------------------------------------------- actions

class RunIn(BaseModel):
    urls: str | None = Field(None, max_length=20000)


class SendIn(BaseModel):
    subject: str = Field(max_length=200)
    text: str = Field(max_length=6000)


class TextIn(BaseModel):
    text: str = Field(max_length=6000)


class ValueIn(BaseModel):
    value: str | bool


@app.post("/api/run")
def run(b: RunIn):
    urls = [u for u in b.urls.replace(",", "\n").splitlines() if u.strip()] if b.urls and b.urls.strip() else None
    if urls and len(urls) > 60:
        raise HTTPException(400, "Paste at most 60 websites at a time")
    if not pipeline.start_async("manual_list" if urls else "manual_button", urls):
        raise HTTPException(409, "A run is already going")
    return {"ok": True}


@app.post("/api/companies/{cid}/send")
def send(cid: int, b: SendIn):
    return {"ok": True, "thread_id": engine.send_first(cid, b.subject, b.text).id}


@app.post("/api/companies/{cid}/regenerate")
def regenerate(cid: int):
    with session() as s:
        if s.scalar(select(Thread.id).where(Thread.company_id == cid)):
            raise HTTPException(409, "This company has already been emailed")
        if not s.get(Company, cid):
            raise HTTPException(404)
    drafter.draft_for(cid, regenerate=True)
    return {"ok": True}


@app.get("/api/threads/{tid}")
def thread(tid: str):
    with session() as s:
        t = s.get(Thread, tid)
        if not t:
            raise HTTPException(404)
        name = s.get(Company, t.company_id).name
        ms = s.scalars(select(Message).where(Message.thread_id == tid).order_by(Message.at, Message.id)).all()
    last = next((m for m in reversed(ms) if m.direction == "in" and m.label), None)
    return {"id": tid, "company": name, "state": t.state, "owner": t.owner, "suppressed": t.suppressed,
            "messages": [{"dir": m.direction, "at": _clock(m.at), "text": m.body_clean or m.body if m.direction == "in" else m.body, "kind": m.kind} for m in ms],
            "reading": {"label": last.label, "sub": last.sub_intent, "others": last.other_labels, "reason": last.reason, "quote": last.evidence_quote,
                        "confidence": last.confidence, "flags": last.risk_flags, "judge": last.judge_label, "disagreement": last.disagreement} if last else None}


@app.post("/api/threads/{tid}/reply")
def reply(tid: str, b: TextIn):
    _need(tid)
    engine.human_reply(tid, b.text)
    return {"ok": True}


@app.post("/api/threads/{tid}/owner")
def owner(tid: str, b: ValueIn):
    _need(tid)
    if b.value not in ("agent", "human"):
        raise HTTPException(400)
    engine.set_owner(tid, str(b.value))
    return {"ok": True}


def _need(tid: str) -> None:
    with session() as s:
        if not s.get(Thread, tid):
            raise HTTPException(404)


@app.post("/api/pause")
def pause(b: ValueIn):
    set_setting("paused", b.value is True)
    emit("paused" if b.value is True else "resumed", "All sending is paused" if b.value is True else "Sending resumed")
    return {"ok": True}


@app.post("/api/escalations/{eid}/resolve")
def resolve(eid: int):
    with session() as s:
        e = s.get(Escalation, eid)
        if e:
            e.status = "resolved"
    emit("resolved", "Item marked as handled")
    return {"ok": True}


@app.get("/api/companies")
def companies():
    with session() as s:
        crm = {r.company_id: r.stage for r in s.scalars(select(CrmRecord))}
        return [{"id": c.id, "name": c.name, "website": c.website, "status": c.status, "fit": c.icp_fit, "reason": c.reason or c.reasoning, "stage": c.stage,
                 "employees": "-".join(map(str, c.evidence["size"]["range"])) if (c.evidence.get("size") or {}).get("range") else c.employees, "score": c.score, "signs": len(icp.signs(c.evidence)) if (c.evidence or {}).get("certified") else 0, "extra": len(icp.moments(c.evidence)), "looked": bool((c.evidence or {}).get("second_look")), "crm": crm.get(c.id, "New lead" if c.icp_fit else ""), "pages": c.pages}
                for c in s.scalars(select(Company).order_by(Company.id.desc()).limit(300))]


def _accept(cid: int) -> None:
    try:
        pipeline.accept(cid)
    except Exception as e:  # noqa: BLE001 - it goes back to waiting, never lost half-way
        emit("accept_failed", f"Could not add this company: {type(e).__name__}. Please try again", company_id=cid)
    with session() as s:
        c = s.get(Company, cid)
        if c.status == "researching":
            c.status = "manual_review"


@app.post("/api/companies/{cid}/decide")
def decide_company(cid: int, body: dict):
    """A person answers for a "please check" company: yes or no. Only those; a certified company or a competitor can never be waved through."""
    yes = body.get("fit") is True
    with session() as s:
        c = s.get(Company, cid)
        if not c or c.status != "manual_review" or c.icp_fit:
            raise HTTPException(409, "This company is not waiting for a decision")
        name = c.name
        c.status = "researching" if yes else "dropped"    # a second click finds nothing to decide
        if not yes:
            c.reason = "you said no"
    if yes:
        threading.Thread(target=_accept, args=(cid,), daemon=True).start()
    else:
        emit("dropped", f"You said no to {name}", company_id=cid)
    return {"ok": True}


@app.get("/api/companies/{cid}/why")
def why(cid: int):
    with session() as s:
        c = s.get(Company, cid)
        if not c or not (c.evidence or {}).get("certified"):
            raise HTTPException(404, "This company has not been researched yet")
        order = sorted(s.scalars(select(Company).where(Company.icp_fit.is_(True))), key=lambda x: ("please_check" in (x.flags or []), -(x.score or 0), x.id))
        above, fits = [x.id for x in order].index(cid) if c.icp_fit else 0, len(order)
        return {"name": c.name, "score": c.score, "rank": above + 1 if c.icp_fit else None, "fits": fits, **icp.explain(c.evidence, c.stage), "fit": c.icp_fit, "status": c.status, "reason": c.reason}


@app.get("/api/learning")
def learning():
    with session() as s:
        names = dict(s.execute(select(Company.id, Company.name)).all())
        return {"pairs": [{"company": names.get(p.company_id), "score": p.score, "categories": p.categories, "reasons": p.reasons, "before": p.ai_text,
                           "after": p.final_text} for p in s.scalars(select(LearningPair).order_by(LearningPair.id.desc()).limit(50))],
                "rules": [{"id": r.id, "text": r.text, "status": r.status, "support": r.support} for r in s.scalars(select(StyleRule).order_by(StyleRule.id.desc()))]}


@app.post("/api/rules/{rid}")
def rule(rid: int, b: ValueIn):
    if b.value not in ("approved", "rejected"):
        raise HTTPException(400)
    with session() as s:
        r = s.get(StyleRule, rid)
        if not r:
            raise HTTPException(404)
        r.status = str(b.value)
    emit("rule", f"Style rule {b.value}: {r.text}")
    return {"ok": True}


@app.get("/api/evals")
def evals():
    p = ROOT / "evals" / "latest.json"
    two = ROOT / "evals" / "two_inbox.json"
    out = json.loads(p.read_text()) if p.exists() else {"summary": None, "cases": []}
    return out | {"two_inbox": json.loads(two.read_text()) if two.exists() else None}


@app.get("/api/tools")
def tools_log():
    with session() as s:
        return [{"at": _clock(t.at), "tool": t.tool, "attempt": t.attempt, "status": t.status, "error": t.error}
                for t in s.scalars(select(ToolCall).where(ToolCall.status != "ok").order_by(ToolCall.id.desc()).limit(60))]


