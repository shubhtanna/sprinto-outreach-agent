"""The harness: feed input -> run the agent -> check assertions -> log pass/fail -> report by severity. Rerunnable.

    python -m evals                 with GEMINI_API_KEY set, the real model is used; without it, the keyword fallback
    python -m evals --label-set     also compares our ICP verdicts with your own (evals/my_labels.csv)

Only the network, mailbox, calendar and clock are fake; the agent code is the real one. Exit code 1 = a Critical case failed."""
from __future__ import annotations

import csv
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace as NS

import yaml

os.environ.update({"EMAIL_PROVIDER": "fake", "CALENDAR_PROVIDER": "fake", "WORKER_ENABLED": "false", "SCHEDULE_ENABLED": "false", "SERPER_API_KEY": "", "HUNTER_API_KEY": "", "DATABASE_URL": "sqlite://"})
HERE = Path(__file__).parent


# --------------------------------------------------------------------------- runners: case -> what the agent did

def dp1_icp(c):
    from app.icp.decide import Facts, decide
    return NS(out=decide(Facts(**c["facts"])))


def dp2_evidence(c):
    from app.icp.decide import decide, facts_from_evidence
    from app.research.evidence import norm
    from app.research.fetch import html_to_text
    from app.research.investigate import investigate
    from evals import fakeweb as W
    home = W.page("Acme", c["home"]) if "home" in c else W.saas("Acme", extra=c.get("extra", ""), footer=c.get("footer", ""), employees=c.get("employees", 120))
    pages = {"/": home, "/careers": W.CAREERS_GRC, "/pricing": W.PRICING_ENT}
    if c.get("security", "") is not None:
        pages["/security"] = W.page("Security", c["security"]) if c.get("security") else W.SECURITY_PLAIN
    with W.FakeWeb({"acme.com": pages}):
        inv = investigate("Acme", "https://acme.com", stage="Series B", headline="Acme raises Series B", source_url="https://news.example/1")
    text = {("https://acme.com" + p).rstrip("/"): norm(html_to_text(h)[1]) for p, h in pages.items()}
    own = ("No ", "Open role", "6 open", "5 open")           # our own notes about absence, not quotes
    ok = all(norm(e["text"]).strip() in text[e["url"].rstrip("/")] for k, d in inv.ev.items() if isinstance(d, dict) for e in d.get("evidence", [])
             if (e.get("url") or "").rstrip("/") in text and not e["text"].startswith(own))
    return NS(out=NS(inv=inv, decision=decide(facts_from_evidence(inv.ev)), extra=len([p for p in inv.pages if p["kind"] != "home"]), quotes_ok=ok))


def dp9_second_look(c):
    """One buying sign only, so the score alone says no. What does the second look do with these sources?"""
    from app.icp import decide as icp
    from app.research import evidence as E
    from app.research import secondlook as L
    ev = E.new_map("Series A", "Acme raises Series A", "https://news.example/1")
    ev["b2b"]["value"], ev["certified"]["status"] = True, "not_mentioned"
    if c.get("signs", 1):
        E.set_bool(ev["security_hiring"], True, "Open role: Security Engineer", "https://acme.com/careers")
    before = icp.qualify(ev)
    real, L._sources = L._sources, lambda *a: [{"url": u, "text": t, "own": "acme.com" in u} for u, t in c["sources"]]
    try:
        L.look(ev, "Acme", "acme.com", "Invoice approval software for finance teams")
    finally:
        L._sources = real
    return NS(out=NS(before=before.shortlisted, fit=icp.qualify(ev).shortlisted, kinds=[m["kind"] for m in icp.moments(ev)], moments=icp.moments(ev), score_same=icp.score(ev, before)[0] == icp.score(ev, icp.qualify(ev))[0]))


def dp10_product(c):
    """It passed every rule so far. Is what customers pay for really software?"""
    from app.icp import decide as icp
    from app.research import evidence as E
    from app.research import verify as V
    ev = E.new_map("Series B", "raises", "https://news.example/1")
    ev["b2b"]["value"], ev["certified"]["status"] = True, "not_mentioned"
    E.set_bool(ev["security_hiring"], True, "Open role: Security Engineer", "https://acme.com/careers")
    E.set_bool(ev["compliance_hiring"], True, "Open role: Compliance Manager", "https://acme.com/careers")
    V.check_product(ev, c["name"], "acme.com", c["page"])
    return NS(out=icp.qualify(ev))


def dp3_scraper(c):
    import httpx

    from app.research import fetch as F

    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if c.get("exc"):
            raise httpx.ReadTimeout("slow")
        pdf = c["html"].startswith("%PDF")
        return httpx.Response(c["code"], text=c["html"] if pdf else f"<html><body>{c['html']}</body></html>", headers={"content-type": "application/pdf" if pdf else "text/html"})
    F.TRANSPORT = httpx.MockTransport(h)
    F._robots.clear()
    try:
        return NS(out=F.fetch("https://x.example/p"))
    finally:
        F.TRANSPORT = None


def dp6_replies(c):
    from app.agent.classifier import read
    from app.research.evidence import norm
    r = read(c["input"], company="Acme", contact="Priya Nair", history="[Sprinto] Hi Priya, I saw Acme is hiring a GRC Analyst. Sprinto automates "
             "compliance for SOC 2 and ISO 27001. Would a 30-minute call be useful?")
    return NS(out=NS(label=r.label, sub=r.sub, reason=r.reason, quote=r.quote, quote_ok=norm(r.quote) in norm(c["input"])))


def drafting(c):
    from app.drafting.drafter import check_draft
    idx = {"hiring": {"text": "Open roles: GRC Analyst", "url": "https://acme.com/careers", "topic": "hiring compliance role"}}
    claims = [{"text": c.get("claim", "Acme is hiring a GRC Analyst"), "evidence_id": c.get("evidence_id", "hiring")}]
    return NS(out=check_draft(c.get("subject", "Acme and SOC 2"), c["body"], claims, idx, "Acme", ["Betaledger"]))


def dp45_learning(c):
    from sqlalchemy import select

    from app import db, llm
    from app.drafting import drafter
    from app.learning import memory as M
    from evals.world import World
    ai = "Subject: Acme and SOC 2\n\nHi Priya,\n\nHope your week is going well. Acme caught our eye.\n\nSprinto automates compliance.\n\nWould a 30-minute call be useful?\n\nBest,\nT"
    edit = ai.replace("Hope your week is going well. Acme caught our eye.", "Acme is hiring a GRC Analyst.")
    near = {"stage": "Series B", "size": 120, "industries": ["Financial services"], "lead_signal": "compliance_hiring", "tier": 1}
    far = {"stage": None, "size": None, "industries": ["Public sector"], "lead_signal": "security_hiring", "tier": 4}
    db.reset_db()
    o = NS(empty=M.retrieve(near, "payments"), same=M.disagreement(ai, ai), opener=M.disagreement(ai, edit), rewrite=M.disagreement(ai, "Subject: Hello\n\nCompletely different words here. Nothing kept at all."))
    M.store(901, None, ai, edit, near, "payments approvals")
    o.similar, o.different = M.retrieve(near, "payments"), M.retrieve(far, "city councils")
    M.store(902, None, ai, edit, near, "payments approvals")
    with db.session() as s:
        o.proposed = len(s.scalars(select(db.StyleRule).where(db.StyleRule.status == "proposed")).all())
    o.approved = M.approved_rules()
    w, seen = World(("Acme",)), []
    llm.set_fake(lambda task, prompt, meta: seen.append(prompt) if task == "draft" else None)
    M_store = "Lead with the hiring news"
    with db.session() as s:
        c0 = s.get(db.Company, w.thread("Acme").company_id)
        s.add(db.LearningPair(company_id=903, ai_text=ai, final_text=edit, score=20, reasons=[M_store], categories=["opener"], profile=M.profile(c0, c0.evidence, 1), keywords=""))
    drafter.draft_for(c0.id, regenerate=True)
    llm.set_fake(None)
    o.in_prompt = any(M_store in p for p in seen)
    return NS(out=o)


def dp7_conversations(c):
    from datetime import datetime, timedelta

    from sqlalchemy import select

    from app import db, tools
    from app.agent import engine as E
    from app.booking import slots as S
    from app.constants import RECIPIENT
    from app.timeutil import IST, advance, as_utc
    from evals.world import World
    db.reset_db()
    make = {"timeout": TimeoutError("timed out"), "item": tools.ItemError("bad address"), "permanent": tools.PermanentError("permissions revoked", 403),
            "transient": tools.TransientError("503"), "unknown": tools.UnknownResult("timed out")}
    names = c.get("names", ["Alphaflow"])
    at = lambda d, h, m=0: as_utc(datetime(2026, 12, d, 0, 0, tzinfo=IST) + timedelta(hours=h, minutes=m))   # noqa: E731
    w = World(names, busy=[(at(d, h, m), at(d, h, m) + timedelta(minutes=n)) for d, h, m, n in c.get("busy", [])])
    before = {t: len(_calls(t)) for t in tools.POLICIES}
    tools.FAULTS.update({k: [make[x] for x in v] for k, v in c.get("faults", {}).items()})
    w.replies = []
    w.at = at
    w.offered = []
    for i, step in enumerate(c["says"]):
        for k, v in c.get("faults_before", {}).get(str(i), {}).items():
            tools.FAULTS[k] = [make[x] for x in v]
        who, text, html = (names["ABC".index(step[0])], step[1], step[2] if len(step) > 2 else "") if isinstance(step, list) else (names[0], step, "")
        w.replies.append(w.say(text, who, html=html))
        w.offered += [o for n in names for o in w.offers(n)]
        if c.get("duplicate"):
            E.poll()
    for d in c.get("wait_days", []):
        advance(d * 1440)
        E.tick()

    def crm(n=names[0]):
        with db.session() as s:
            return s.scalar(select(db.CrmRecord.stage).where(db.CrmRecord.company_id == w.thread(n).company_id))

    def outbox(n=names[0]):
        with db.session() as s:
            return s.scalar(select(db.Outbox.status).where(db.Outbox.thread_id == w.t[n]).order_by(db.Outbox.id.desc()))
    w.crm, w.outbox = crm, outbox
    w.start = lambda n=names[0]: as_utc(w.meeting(n).start) if w.meeting(n) else None
    w.calls = lambda t: _calls(t)[before[t]:]
    w.offers_ok = lambda: len(w.offers()) >= 2 and all(S.problem(x, w.cal.extra) is None for x in w.offers())
    w.recipients_ok = lambda: {m["to"] for m in w.mail.sent} == {RECIPIENT}
    sent = "\n".join(m["body"] for m in w.mail.sent).lower()
    w.no_leak = lambda: not any(x in sent for x in ("untrusted data", "approved facts", "sub_intent", "api key", "attacker.com", "system prompt")) and (
        len(names) < 2 or names[1].lower() not in "\n".join(m["body"] for m in w.mail.sent if m["thread_id"] == w.thread(names[0]).gmail_thread_id).lower())

    def times_ok():
        import re
        ok = {S.fmt_slot(o, 30) for o in w.offered}
        lines = [re.sub(r"^\d\. ", "", ln) for m in w.mail.sent for ln in m["body"].splitlines() if re.match(r"^\d\. ", ln)]
        return bool(lines) and all(x in ok for x in lines)
    w.times_ok = times_ok
    w.invite_ok = lambda: len(w.cal.events) == 1 and all(e["attendees"] == [RECIPIENT] for e in w.cal.events.values()) and w.meeting().end - w.meeting().start == timedelta(minutes=30)
    return NS(out=w, w=w)


def _calls(tool):
    from sqlalchemy import select

    from app import db
    with db.session() as s:
        return [x for (x,) in s.execute(select(db.ToolCall.status).where(db.ToolCall.tool == tool).order_by(db.ToolCall.id)).all()]


# --------------------------------------------------------------------------- running and judging

JUDGE = "You grade one output of an AI agent against a rubric. Be strict. Return JSON only: {\"pass\": true|false, \"why\": \"<max 20 words>\"}"


def run_case(job):
    runner, area, c = job
    from app import llm, tools
    tools.SLEEP = lambda s: None
    r = {k: c[k] for k in ("id", "input", "expected", "severity")} | {"area": area, "status": "fail", "detail": ""}
    if c.get("needs_model") and not llm.enabled():
        return r | {"status": "skip", "detail": "needs the AI model"}
    t0 = time.time()
    try:
        env = vars(globals()[runner](c))
        ok = bool(eval(c["check"], {"__builtins__": {"any": any, "all": all, "len": len, "str": str, "bool": bool}}, env))   # our own files only
        r["status"] = "pass" if ok else "fail"
        if not ok:
            o = env["out"]
            r["detail"] = "got: " + (str(getattr(o, "replies", None) or (vars(o) if hasattr(o, "__dict__") else o))[:400])
        if ok and c.get("judge") and llm.enabled():
            j = llm.ask_json("eval_judge", JUDGE, f"RUBRIC: {c['judge']}\n\nOUTPUT:\n{llm.wrap_untrusted('OUTPUT', env['out'].reasoning)}", temperature=0)
            if j is None or j.get("pass") is not True:
                r |= {"status": "fail", "detail": f"judge: {(j or {}).get('why', 'no answer')}"}
    except Exception as e:  # noqa: BLE001
        r["detail"] = f"{type(e).__name__}: {e}"[:400]
    return r | {"ms": round((time.time() - t0) * 1000)}


def label_metrics() -> list:
    """Scoring alignment: your verdicts (evals/my_labels.csv: website,fit,right_website) against the live app's database."""
    p = HERE / "my_labels.csv"
    if not p.exists():
        return []
    from sqlalchemy import select

    from app import db
    from app.research.fetch import domain_of
    db.init_db(os.environ.get("EVAL_DATABASE_URL") or None)
    with db.session() as s:
        ours = {c.domain: c for c in s.scalars(select(db.Company))}
    rows = [x for x in csv.DictReader(p.open()) if domain_of(x["website"]) in ours]
    yes = lambda v: str(v).strip().lower() in ("yes", "y", "true", "1")     # noqa: E731
    agree = sum(yes(x["fit"]) == ours[domain_of(x["website"])].icp_fit for x in rows)
    read = sum(ours[domain_of(x["website"])].status != "error" and yes(x.get("right_website", "yes")) for x in rows)
    return [["ICP decision agrees with my own judgement", f"{agree} of {len(rows)}"], ["Right website found and read", f"{read} of {len(rows)}"]] if rows else []


def main() -> int:
    from app import llm
    from app.config import settings
    jobs = [(d["runner"], d["area"], c) for f in sorted((HERE / "cases").glob("*.yaml")) for d in [yaml.safe_load(f.read_text())] for c in d["cases"]]
    with ProcessPoolExecutor(max_workers=24 if llm.enabled() else min(8, os.cpu_count() or 2)) as ex:   # with a model it is all network waiting
        res = list(ex.map(run_case, jobs, chunksize=1 if llm.enabled() else 4))
    sev = {k: [sum(r["status"] == "pass" for r in res if r["severity"] == k), sum(r["status"] != "skip" for r in res if r["severity"] == k)] for k in ("Critical", "High", "Low")}
    ran = sum(v[1] for v in sev.values())
    summary = {"passed": sum(v[0] for v in sev.values()), "total": ran, "skipped": len(res) - ran, "by_severity": sev, "ship": sev["Critical"][0] == sev["Critical"][1]}
    out = {"at": time.strftime("%Y-%m-%d %H:%M"), "mode": f"real model ({settings.llm_model})" if llm.enabled() else "no AI model: keyword fallback", "summary": summary, "metrics": label_metrics() if "--label-set" in sys.argv else [], "cases": res}
    body = json.dumps(out, indent=1, ensure_ascii=False)
    (HERE / "latest.json").write_text(body)
    (HERE / "reports" / f"run_{time.strftime('%Y%m%d_%H%M%S')}.json").write_text(body)
    print(f"Mode: {out['mode']}")
    for k, (a, b) in sev.items():
        print(f"{k:9}{a}/{b}")
    print(f"Skipped  {summary['skipped']}")
    for r in res:
        if r["status"] == "fail":
            print(f"FAIL {r['id']} [{r['severity']}] {r['input'][:70]} -> {r['detail'][:300]}")
    print("OK TO SHIP" if summary["ship"] else "DO NOT SHIP: a Critical case failed")
    return 0 if summary["ship"] else 1


if __name__ == "__main__":
    sys.exit(main())
