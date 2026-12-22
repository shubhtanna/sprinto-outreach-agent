"""Feedback loop (class slide): Act -> Signal -> Capture -> Store -> Retrieve -> Apply.

Signal  : edit disagreement 0-100 between the AI draft and what the human actually sent.
Capture : what changed (hook / angle / pitch / CTA / length / tone / subject) with a reason.
Store   : before-after pair + the company profile (Postgres).
Retrieve: past pairs for similar companies (profile similarity + keyword overlap, with a relevance floor).
Apply   : examples ("write like this") and corrections ("don't repeat this") injected into the next draft prompt.
"""
from __future__ import annotations

import difflib
import math
import re
from collections import Counter

from sqlalchemy import select

from app import llm
from app.db import LearningPair, StyleRule, session
from app.drafting.validators import content_words

CATEGORIES = ("opener", "pitch", "cta", "length", "tone", "subject", "claims", "personalization", "structure", "signoff")

JUDGE_SYSTEM = "You compare an AI-written sales email with the version a human actually sent. Return JSON only."
JUDGE_PROMPT = """AI DRAFT:
{ai}

SENT VERSION:
{final}

Return {{"score": <0-100, how much the human disagreed with the draft in substance>,
 "categories": [<any of: opener, pitch, cta, length, tone, subject, claims, personalization, structure, signoff>],
 "reasons": ["<one short general lesson per change, e.g. 'Open with the trigger, not small talk'>"]}}"""


def diff_stats(ai: str, final: str) -> dict:
    aw, fw = ai.split(), final.split()
    wr = 1 - difflib.SequenceMatcher(None, aw, fw, autojunk=False).ratio() if (aw or fw) else 0.0
    al = [l for l in ai.splitlines() if l.strip()]
    fl = [l for l in final.splitlines() if l.strip()]
    lr = 1 - difflib.SequenceMatcher(None, al, fl, autojunk=False).ratio() if (al or fl) else 0.0
    subj = (ai.splitlines()[:1] != final.splitlines()[:1])
    return {"word_ratio": round(wr, 3), "line_ratio": round(lr, 3), "subject_changed": subj,
            "len_ai": len(aw), "len_final": len(fw)}


def rule_categories(ai: str, final: str, st: dict) -> tuple[list[str], list[str]]:
    cats, reasons = [], []
    a_lines = [l for l in ai.splitlines() if l.strip()]
    f_lines = [l for l in final.splitlines() if l.strip()]
    a_body = a_lines[2:3] if len(a_lines) > 2 else a_lines[:1]
    f_body = f_lines[2:3] if len(f_lines) > 2 else f_lines[:1]
    if a_body != f_body:
        cats.append("opener")
        reasons.append("Rewrote the opening line: lead with the specific trigger")
    if st["subject_changed"]:
        cats.append("subject")
        reasons.append("Changed the subject line")
    if st["len_final"] < st["len_ai"] * 0.85:
        cats.append("length")
        reasons.append("Made it shorter")
    elif st["len_final"] > st["len_ai"] * 1.15:
        cats.append("length")
        reasons.append("Added detail")
    if re.search(r"sprinto", " ".join(a_lines[2:4]), re.I) and not re.search(r"sprinto", " ".join(f_lines[2:4]), re.I):
        cats.append("pitch")
        reasons.append("Moved the Sprinto pitch later")
    a_last = next((l for l in reversed(a_lines) if "?" in l), "")
    f_last = next((l for l in reversed(f_lines) if "?" in l), "")
    if a_last != f_last:
        cats.append("cta")
        reasons.append("Shortened or changed the ask" if len(f_last) < len(a_last) else "Changed the ask")
    return cats, reasons


def disagreement(ai: str, final: str) -> dict:
    st = diff_stats(ai, final)
    structural = 100 * (0.45 * st["word_ratio"] + 0.20 * st["line_ratio"] + 0.05 * st["subject_changed"]) / 0.70
    cats, reasons = rule_categories(ai, final, st)
    score = structural
    if ai.strip() != final.strip() and llm.enabled():
        j = llm.ask_json("edit_judge", JUDGE_SYSTEM, JUDGE_PROMPT.format(ai=ai, final=final), temperature=0,
                         validate=lambda o: None if isinstance(o, dict) and isinstance(o.get("score"), (int, float)) else "need score")
        if j:
            score = 0.7 * structural + 0.3 * max(0, min(100, float(j["score"])))
            cats = [c for c in (j.get("categories") or []) if c in CATEGORIES] or cats
            reasons = [str(r)[:120] for r in (j.get("reasons") or [])][:5] or reasons
    if ai.strip() == final.strip():
        score, cats, reasons = 0.0, [], []
    return {"score": round(min(100.0, score), 1), "categories": cats, "reasons": reasons, **st}


def profile(company, ev: dict, contact_tier: int | None) -> dict:
    return {"stage": ev.get("stage", {}).get("funding_stage"), "size": ev.get("size", {}).get("value"),
            "industries": ev.get("regulated_data", {}).get("areas", []),
            "lead_signal": lead_signal(ev), "tier": contact_tier,
            "frameworks": ev.get("certified", {}).get("frameworks", [])}


def lead_signal(ev: dict) -> str:
    for k in ("compliance_hiring", "certification_in_progress", "enterprise_focus", "security_hiring", "regulated_data"):
        if k == "certification_in_progress":
            if ev.get("certified", {}).get("status") == "in_progress":
                return k
        elif ev.get(k, {}).get("value") is True:
            return k
    return "funding"


def keywords(company, ev: dict) -> str:
    parts = [ev.get("one_liner") or "", " ".join(ev.get("regulated_data", {}).get("areas", [])),
             " ".join(ev.get("compliance_hiring", {}).get("roles", [])), lead_signal(ev)]
    return " ".join(content_words(" ".join(parts)))[:2000]


def store(company_id: int, draft_id: int | None, ai_text: str, final_text: str, prof: dict, kw: str) -> dict:
    d = disagreement(ai_text, final_text)
    with session() as s:
        s.add(LearningPair(company_id=company_id, draft_id=draft_id, ai_text=ai_text, final_text=final_text,
                           score=d["score"], categories=d["categories"], reasons=d["reasons"], profile=prof, keywords=kw))
    propose_rules()
    return d


def _meta_sim(a: dict, b: dict) -> float:
    stages = ["Series A", "Series B", "Series C"]
    s = 0.0
    if a.get("stage") and b.get("stage"):
        if a["stage"] == b["stage"]:
            s += 0.25
        elif a["stage"] in stages and b["stage"] in stages and abs(stages.index(a["stage"]) - stages.index(b["stage"])) == 1:
            s += 0.12
    if a.get("size") and b.get("size"):
        s += 0.2 * max(0.0, 1 - abs(math.log10(a["size"]) - math.log10(b["size"])))
    ia, ib = set(a.get("industries") or []), set(b.get("industries") or [])
    if ia or ib:
        s += 0.2 * (len(ia & ib) / len(ia | ib))
    if a.get("lead_signal") == b.get("lead_signal"):
        s += 0.2
    if a.get("tier") and b.get("tier"):
        s += 0.15 * (1.0 if a["tier"] == b["tier"] else 0.5 if abs(a["tier"] - b["tier"]) == 1 else 0)
    return s


def retrieve(prof: dict, kw: str, k: int = 3, exclude_company: int | None = None) -> dict:
    """DP4 Retrieve-relevance: only neighbours above a similarity floor are used."""
    with session() as s:
        rows = s.scalars(select(LearningPair).order_by(LearningPair.id.desc()).limit(300)).all()
    rows = [r for r in rows if r.company_id != exclude_company]
    if not rows:
        return {"examples": [], "corrections": [], "why": []}
    q = Counter(kw.split())
    scored = []
    for r in rows:
        meta = _meta_sim(prof, r.profile or {})
        kwr = Counter((r.keywords or "").split())
        overlap = sum((q & kwr).values()) / (sum(q.values()) or 1)
        total = 0.7 * meta + 0.3 * overlap
        if meta >= 0.35 or overlap >= 0.2:
            scored.append((total, meta, overlap, r))
    scored.sort(key=lambda x: -x[0])
    top = scored[:k]
    examples = [r.final_text for _, _, _, r in top]
    corrections = []
    for _, _, _, r in top:
        corrections += [x for x in (r.reasons or []) if x not in corrections]
    why = [{"company_id": r.company_id, "score": round(t, 2),
            "why": f"{(r.profile or {}).get('stage') or '?'} · {(r.profile or {}).get('lead_signal')} · meta {m:.2f}"}
           for t, m, o, r in top]
    return {"examples": examples, "corrections": corrections[:5], "why": why}


def propose_rules() -> None:
    """A reason seen in >=2 edits becomes a proposed style rule; it is used only after a human approves it."""
    with session() as s:
        rows = s.scalars(select(LearningPair).order_by(LearningPair.id.desc()).limit(30)).all()
        notes = [x for r in rows for x in (r.reasons or [])]
        have = [r.text for r in s.scalars(select(StyleRule)).all()]
        counts = Counter(notes)
        if len(rows) >= 2 and len(notes) >= 2 and llm.enabled():
            # the model words the same lesson differently each time, so exact matching would never see a repeat
            o = llm.ask_json("rules", "You turn notes about edits to sales emails into general style rules. Return JSON only.",
                             "NOTES (one line per edit):\n" + "\n".join(f"{i}. {'; '.join(r.reasons or [])}" for i, r in enumerate(rows) if r.reasons) +
                             "\n\nEXISTING RULES:\n" + "\n".join(have) + "\n\nReturn {\"rules\": [{\"text\": \"<max 14 words>\", \"edits\": [<numbers of the "
                             "notes that support it>]}]}. Only rules supported by at least 2 different edits, not already covered. At most 3.", temperature=0,
                             validate=lambda x: None if isinstance(x, dict) and isinstance(x.get("rules"), list) else "need rules")
            if o:
                counts = Counter({str(x["text"])[:140]: len(set(x.get("edits") or [])) for x in o["rules"] if isinstance(x, dict) and x.get("text")})
        for text, n in counts.items():
            if n >= 2:
                ex = s.scalar(select(StyleRule).where(StyleRule.text == text))
                if ex:
                    ex.support = n
                else:
                    s.add(StyleRule(text=text, support=n))


def approved_rules() -> list[str]:
    with session() as s:
        return [r.text for r in s.scalars(select(StyleRule).where(StyleRule.status == "approved")).all()]


def trend() -> list[dict]:
    with session() as s:
        rows = s.scalars(select(LearningPair).order_by(LearningPair.id)).all()
    return [{"n": i + 1, "score": r.score, "company_id": r.company_id, "categories": r.categories} for i, r in enumerate(rows)]
