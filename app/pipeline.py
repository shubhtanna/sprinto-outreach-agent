"""Steps 1-5 as one run: discover -> shortlist -> research -> ICP decision -> contact -> draft.

Started by the "Start process" button, a pasted website list, or the 8 AM weekday cron. One run at a time.
Every step writes an event, so the counters on the Live page move while the run is going.
If fewer than MIN_ICP_FIT companies fit, another qualification pass starts by itself.

Two words that are easy to mix up:
  Company.shortlisted = picked for research (the "Shortlisted" counter)
  Company.icp_fit     = passed the ICP decision (what the class evals call `shortlisted == true`)
"""
from __future__ import annotations

import copy

import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app import costs, llm
from app.config import settings
from app.contacts import finder
from app.db import Company, Run, session
from app.discovery import sources, stage1, website
from app.drafting import drafter
from app.events import emit, escalate
from app.icp import decide as icp
from app.research import evidence as E
from app.research import fetch as F
from app.research import investigate as R
from app.research import secondlook, verify
from app.timeutil import utcnow

_run_lock = threading.Lock()
WORKERS = 10


def is_running() -> bool:
    return _run_lock.locked()


def start_async(trigger: str, urls: list[str] | None = None) -> bool:
    """False if a run is already going."""
    if not _run_lock.acquire(blocking=False):
        return False
    threading.Thread(target=_locked_run, args=(trigger, urls), daemon=True).start()
    return True


def run_sync(trigger: str, urls: list[str] | None = None) -> dict | None:
    if not _run_lock.acquire(blocking=False):
        return None
    return _locked_run(trigger, urls)


def _locked_run(trigger: str, urls: list[str] | None) -> dict:
    try:
        return _run(trigger, urls)
    finally:
        _run_lock.release()


# --------------------------------------------------------------------------- input

def clean_urls(raw: list[str]) -> tuple[list[str], list[dict]]:
    """Normalise a pasted list. Returns (unique urls, rejected [{input, reason}])."""
    ok, bad, seen = [], [], set()
    for line in raw:
        line = (line or "").strip()
        if not line:
            continue
        u = F.normalize_url(line)
        if not u:
            bad.append({"input": line[:100], "reason": "invalid URL"})
            continue
        d = F.domain_of(u)
        if d in seen:
            bad.append({"input": line[:100], "reason": "duplicate"})
            continue
        seen.add(d)
        ok.append(f"https://{d}")
    return ok, bad


def _seen() -> tuple[set[str], set[str]]:
    with session() as s:
        rows = s.execute(select(Company.norm_name, Company.domain)).all()
    return {n for n, _ in rows if n}, {d for _, d in rows if d}


# --------------------------------------------------------------------------- one company

def _shortlist(run_id: int, name: str, site: str, cand: stage1.Candidate | None = None) -> int:
    with session() as s:
        c = Company(run_id=run_id, name=name, norm_name=stage1.norm_name(name), domain=F.domain_of(site), website=site,
                    status="researching", shortlisted=True)
        if cand:
            c.stage, c.amount, c.one_liner = cand.stage, cand.amount, cand.one_liner
            c.headline, c.source, c.source_url = cand.item.title, cand.item.source, cand.item.url
        s.add(c)
        s.flush()
        cid = c.id
    emit("shortlisted", f"Shortlisted {name}", company_id=cid)
    return cid


def research_company(company_id: int, home: F.Page | None = None) -> bool:
    """Research + decide + contact + draft. Returns True if it is an ICP fit. Never raises."""
    try:
        with session() as s:
            c = s.get(Company, company_id)
        inv = R.investigate(c.name, c.website, stage=c.stage, headline=c.headline, source_url=c.source_url, home=home)
        ev = inv.ev
        if inv.status == "error":
            _save(company_id, status="error", reason=inv.note, evidence=ev, pages=inv.pages, flags=["needs_human"])
            emit("research_failed", f"{c.name}: {inv.note}; flagged for a human", company_id=company_id)
            return False
        d = icp.qualify(ev, c.stage)
        if d.reason == icp.REASON_SIGNS:               # a low score means look again, not no
            d = _second_look(ev, c.name, c.website, c.one_liner, c.stage, company_id)
        if d.shortlisted or d.reason and d.status == "manual_review":
            d = _prove_wrong(ev, c.name, c.website, c.stage, home)
        pts, reasons = icp.score(ev, d)
        why, srcs = icp.why_fit(c.name, ev, d)
        ev["sources"], ev["score_reasons"] = srcs, reasons
        ev["links_ok"] = True
        _save(company_id, status=d.status, icp_fit=d.shortlisted, reason=d.reason, reasoning=d.reasoning, flags=d.flags,
              score=pts, employees=ev["size"]["value"], evidence=ev, pages=inv.pages, why_fit=why,
              one_liner=c.one_liner or ev["one_liner"], stage=ev["stage"]["funding_stage"] or c.stage)
        if d.status == "manual_review":
            emit("manual_review", f"{c.name}: {d.reasoning}", company_id=company_id)
            return False
        if not d.shortlisted:
            emit("dropped", f"Dropped {c.name}: {d.reason}", company_id=company_id, reason=d.reason)
            return False
        emit("icp_fit", f"{c.name} fits the ICP: {why}", company_id=company_id, score=pts)
        _contact_and_draft(company_id, c.name, c.domain, ev)
        return True
    except Exception as e:  # one bad company must never stop the run
        emit("research_failed", f"Company {company_id}: {type(e).__name__}: {str(e)[:160]}", company_id=company_id,
             trace=traceback.format_exc()[-1500:])
        _save(company_id, status="error", reason=f"{type(e).__name__}: {str(e)[:200]}")
        return False


def _prove_wrong(ev: dict, name: str, site: str, stage: str | None, home: F.Page | None = None):
    """It looks like a fit: now try to prove it is not one. What do customers pay for, and is it certified already?"""
    dom = F.domain_of(site)
    verify.check_product(ev, name, dom, home.text if home is not None and home.ok else None)
    if icp.qualify(ev, stage).status != "dropped":
        verify.verify(ev, name, dom)
    return icp.qualify(ev, stage)


def accept(company_id: int) -> None:
    """A person says yes to a "please check" company. It joins the list and gets a contact and a draft like any other."""
    with session() as s:
        c = s.get(Company, company_id)
        ev = {**copy.deepcopy(c.evidence), "accepted": True}
        name, domain, stage = c.name, c.domain, c.stage
    d = icp.qualify(ev, stage)
    if not d.shortlisted:
        return
    _save(company_id, evidence=ev, status=d.status, icp_fit=True, reason=None, reasoning=d.reasoning, flags=d.flags, score=icp.score(ev, d)[0])
    emit("accepted", f"You accepted {name}", company_id=company_id)
    _contact_and_draft(company_id, name, domain, ev)
    _rank()


def _second_look(ev: dict, name: str, site: str, what: str | None, stage: str | None, cid: int):
    emit("second_look", f"{name} scored low: taking a second look for a reason to buy now", company_id=cid)
    secondlook.look(ev, name, F.domain_of(site), what or ev.get("one_liner") or "")
    d = icp.qualify(ev, stage)
    if d.shortlisted:
        emit("second_look_found", f"Second look found a reason for {name}: {icp.moments(ev)[0]['label'].lower()}", company_id=cid)
    return d


def _contact_and_draft(company_id: int, name: str, domain: str, ev: dict) -> None:
    contact = finder.find_contact(company_id, name, domain, ev)
    if contact:
        emit("contact_found", f"{name}: {contact['name'] or contact['title']}, {contact['title']}", company_id=company_id)
    else:
        emit("contact_missing", f"{name}: no named contact found", company_id=company_id)
    drafter.draft_for(company_id)


def _save(company_id: int, **kw) -> None:
    with session() as s:
        c = s.get(Company, company_id)
        for k, v in kw.items():
            setattr(c, k, v)


def _research_batch(ids: list[tuple[int, F.Page | None]]) -> int:
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        return sum(1 for ok in ex.map(lambda t: research_company(*t), ids) if ok)


# --------------------------------------------------------------------------- the run

def _discover(lookback: int | None = None) -> list[stage1.Candidate]:
    old = settings.news_lookback_days
    try:
        if lookback:
            settings.news_lookback_days = lookback
        items = sources.collect(lambda m: emit("source", m))
    finally:
        settings.news_lookback_days = old
    seen_names, _ = _seen()
    passed, rejected = stage1.stage1_filter(stage1.extract(items), seen_names)
    emit("discovered", f"Read {len(items)} funding headlines: {len(passed)} candidates kept, {len(rejected)} filtered out",
         items=len(items), kept=len(passed), rejected=[{"company": r.company, "reason": r.skip_reason} for r in rejected[:60]])
    return passed


def _work_through(run_id: int, cands: list[stage1.Candidate], want: int) -> tuple[int, int, list[stage1.Candidate]]:
    """Several companies at a time: find the website, shortlist, research, decide. Research starts the moment a company
    is shortlisted, so both counters move together. Returns (shortlisted, fits, candidates not used)."""
    lock, queue, back = threading.Lock(), list(cands), []
    _, domains = _seen()
    n = {"short": 0, "fits": 0}

    def work() -> None:
        while True:
            with lock:
                if not queue or n["short"] >= want:
                    return
                c = queue.pop(0)
            try:
                site, home, _how = website.resolve(c.company, hint=c.website, context=f"{c.one_liner or ''} {c.item.title} {c.item.summary[:300]}")
            except Exception:  # noqa: BLE001 - one odd website must not stop the others
                site = None
            if not site:
                emit("no_website", f"{c.company}: website not found, skipped (add it by hand if needed)")
                continue
            with lock:
                if F.domain_of(site) in domains:
                    continue
                if n["short"] >= want:
                    back.append(c)
                    return
                domains.add(F.domain_of(site))
                n["short"] += 1
                cid = _shortlist(run_id, c.company, site, c)
            if research_company(cid, home):
                with lock:
                    n["fits"] += 1

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for f in [ex.submit(work) for _ in range(WORKERS)]:
            f.result()
    return n["short"], n["fits"], back + queue


def _run(trigger: str, urls: list[str] | None) -> dict:
    finder.reset_hunter()
    before, cost_from = dict(llm.STATS), costs.last_id()
    with session() as s:
        r = Run(trigger=trigger)
        s.add(r)
        s.flush()
        run_id = r.id
    emit("run_started", f"Run started ({trigger.replace('_', ' ')})", run_id=run_id)
    stats: dict = {"fits": 0, "shortlisted": 0, "passes": 0}
    try:
        leftover: list[stage1.Candidate] = []
        if urls is not None:
            good, bad = clean_urls(urls)
            for b in bad:
                emit("input_skipped", f"Skipped '{b['input']}': {b['reason']}", **b)
            _, domains = _seen()
            batch = []
            for u in good:
                if F.domain_of(u) in domains:
                    emit("input_skipped", f"Skipped {F.domain_of(u)}: already researched")
                    continue
                home = F.fetch(u, respect_robots=False)
                batch.append((_shortlist(run_id, website.name_from_page(u, home), u), home))
            short, fits = len(batch), _research_batch(batch)
        else:
            short, fits, leftover = _work_through(run_id, _discover(), settings.shortlist_size)
        stats["shortlisted"] += short
        stats["fits"] += fits
        stats["passes"] = 1
        # Demo Day rule 2: maintain the ICP threshold
        while stats["fits"] < settings.min_icp_fit and stats["passes"] <= settings.max_requal_passes:
            emit("requalify", f"Only {stats['fits']} ICP fit(s), need {settings.min_icp_fit}: starting qualification pass "
                              f"{stats['passes'] + 1}")
            if not leftover:
                leftover = _discover(lookback=settings.news_lookback_days * (stats["passes"] + 1))
            short, fits, leftover = _work_through(run_id, leftover, settings.shortlist_size)
            stats["passes"] += 1
            stats["shortlisted"] += short
            stats["fits"] += fits
        if stats["fits"] < settings.min_icp_fit:
            escalate("icp_threshold", f"Only {stats['fits']} ICP-fit companies after {stats['passes']} passes. Paste more "
                                      "websites to continue; non-fits are never added to make up the number.")
        _rank()
        stats["llm_calls"] = llm.STATS["calls"] - before["calls"]
        stats["cost_inr"] = costs.summary(cost_from)["total"]
        _finish(run_id, "done", stats)
        emit("run_done", f"Run finished: {stats['shortlisted']} shortlisted, {stats['fits']} ICP fit", **stats)
    except Exception as e:  # noqa: BLE001
        _finish(run_id, "failed", stats, f"{type(e).__name__}: {e}")
        emit("run_failed", f"Run failed: {type(e).__name__}: {str(e)[:200]}", trace=traceback.format_exc()[-1500:])
    return {"run_id": run_id, **stats}


def recheck_certificates() -> None:
    """Companies accepted before the certificate check existed get it once, in the background."""
    with session() as s:
        todo = [(c.id, c.name, c.website, copy.deepcopy(c.evidence)) for c in s.scalars(select(Company).where(Company.icp_fit.is_(True)))
                if (c.evidence or {}).get("certified") and not c.evidence["certified"].get("searched")]
    for cid, name, site, ev in todo:
        try:
            verify.verify(ev, name, F.domain_of(site))
            with session() as s:
                s.get(Company, cid).evidence = ev
        except Exception as e:  # noqa: BLE001
            emit("recheck_failed", f"Could not re-check {name}: {type(e).__name__}", company_id=cid)
    if todo:
        recheck()
    _second_look_at_old_ones()
    _fix_job_links()
    _recheck_products()
    _reopen_wrongly_dropped()


def _recheck_products() -> None:
    """Fits accepted before the product check existed get it once."""
    with session() as s:
        todo = [(c.id, c.name, c.website, c.stage, copy.deepcopy(c.evidence)) for c in s.scalars(select(Company).where(Company.icp_fit.is_(True))) if (c.evidence or {}).get("certified") and not c.evidence.get("product_checked")]
    for cid, name, site, stage, ev in todo:
        try:
            verify.check_product(ev, name, F.domain_of(site))
            _save(cid, evidence=ev)
        except Exception as e:  # noqa: BLE001
            emit("recheck_failed", f"Could not check what {name} sells: {type(e).__name__}", company_id=cid)
    if todo:
        recheck()


def _reopen_wrongly_dropped() -> None:
    """Read again: companies dropped as "already certified" whose own proof names neither SOC 2 nor ISO 27001, and companies dropped for
    a size that did not come from their LinkedIn page (a website's "7 people" was taken for the team)."""
    with session() as s:
        ids = [c.id for c in s.scalars(select(Company).where(Company.reason == icp.REASON_CERTIFIED)) if not (c.evidence or {}).get("reopened")
               and not any(verify.CERT.search(x.get("text") or "") for x in (c.evidence or {}).get("certified", {}).get("evidence", []))]
        ids += [c.id for c in s.scalars(select(Company).where(Company.reason == icp.REASON_SIZE)) if not (c.evidence or {}).get("reopened") and not (c.evidence or {}).get("size", {}).get("range")]
    for cid in ids:
        research_company(cid)
        with session() as s:
            c = s.get(Company, cid)
            c.evidence = {**(c.evidence or {}), "reopened": True}
    if ids:
        _rank()


def _fix_job_links() -> None:
    """Job titles found through search used to carry the link of the first job found. Give each its own link."""
    with session() as s:
        todo = [(c.id, c.name, c.website, copy.deepcopy(c.evidence)) for c in s.scalars(select(Company).where(Company.icp_fit.is_(True))) if (c.evidence or {}).get("certified") and not c.evidence.get("links_ok")]
    dims = ("compliance_hiring", "security_hiring", "enterprise_sales_hiring")
    for cid, name, site, ev in todo:
        try:
            new = E.new_map()
            new["size"]["value"] = 1                   # only the job search is wanted
            R.Investigation(name, site, new).search_signals()
            for d in dims:
                if any("linkedin." in (x.get("url") or "") for x in ev[d]["evidence"]) and new[d]["value"] is True:
                    ev[d] = new[d]
            ev["links_ok"] = True
            _save(cid, evidence=ev)
        except Exception as e:  # noqa: BLE001
            emit("recheck_failed", f"Could not refresh job links for {name}: {type(e).__name__}", company_id=cid)


def _second_look_at_old_ones() -> None:
    """Companies dropped for a low score before the second look existed get one too."""
    with session() as s:
        todo = [(c.id, c.name, c.website, c.domain, c.one_liner, c.stage, copy.deepcopy(c.evidence)) for c in s.scalars(select(Company).where(Company.reason == icp.REASON_SIGNS))
                if (c.evidence or {}).get("certified") and not c.evidence.get("second_look")]

    def one(t) -> None:
        cid, name, site, domain, what, stage, ev = t
        try:
            d = _second_look(ev, name, site, what, stage, cid)
            if d.shortlisted:
                d = _prove_wrong(ev, name, site, stage)
            _save(cid, evidence=ev, status=d.status, icp_fit=d.shortlisted, reason=d.reason, reasoning=d.reasoning, flags=d.flags, score=icp.score(ev, d)[0])
            if d.shortlisted:
                _contact_and_draft(cid, name, domain, ev)
        except Exception as e:  # noqa: BLE001
            emit("recheck_failed", f"Second look at {name} failed: {type(e).__name__}", company_id=cid)

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, todo))
    if todo:
        _rank()


def recheck() -> int:
    """After a rule change: judge the companies already found by today's rules, from the evidence already stored. No new reading."""
    out = []
    with session() as s:
        for c in s.scalars(select(Company)):
            if not (c.evidence or {}).get("certified"):
                continue
            d = icp.qualify(c.evidence, c.stage)
            c.score = icp.score(c.evidence, d)[0]
            if c.icp_fit and d.shortlisted:
                c.flags = d.flags
            if c.icp_fit and not d.shortlisted:
                c.icp_fit, c.status, c.reason, c.reasoning = False, d.status, d.reason, d.reasoning
                out.append((c.id, c.name, d.reason))
    for cid, name, reason in out:
        emit("dropped", f"Re-checked {name}: {reason}", company_id=cid)
    return len(out)


def _rank() -> None:
    with session() as s:
        fits = s.scalars(select(Company).where(Company.icp_fit.is_(True)).order_by(Company.score.desc(), Company.id)).all()
        for i, c in enumerate(fits, 1):
            c.rank = i


def _finish(run_id: int, status: str, stats: dict, error: str | None = None) -> None:
    with session() as s:
        r = s.get(Run, run_id)
        r.status, r.stats, r.error, r.finished_at = status, dict(stats), error, utcnow()


def recover_stuck_runs() -> None:
    """After a restart, runs left 'running' belong to a dead process."""
    with session() as s:
        for r in s.scalars(select(Run).where(Run.status == "running")).all():
            r.status, r.error, r.finished_at = "failed", "server restarted during the run", utcnow()
        for c in s.scalars(select(Company).where(Company.status == "researching")).all():
            c.status, c.reason = "error", "server restarted during research"
