"""Step 5: draft the first email. Personal opener from evidence, late short pitch, one short ask.
The company name is always in the subject and body (Demo Day rule). Claims must cite evidence ids;
code verifies every claim and number before the draft can be sent."""
from __future__ import annotations

import re

from sqlalchemy import select

from app import llm
from app.config import settings
from app.db import Company, Contact, Draft, session
from app.drafting import validators as V
from app.events import emit
from app.learning import memory

DRAFT_SYSTEM = ("You write first cold emails for Sprinto's growth lead. Plain, specific, human, short. "
                "You may only state facts that appear in the EVIDENCE or FACTS lists, cited by id. Return JSON only.")
DRAFT_PROMPT = """Write one email to {name}, {title} at {company}.

EVIDENCE about {company} (cite these ids):
{evidence}

FACTS about Sprinto (the only things you may say about Sprinto; cite the id):
{facts}

Contact context: {brief}
{learning}
Rules:
- Write to {name} directly, as "you" and "your". Never talk about them or {company} in the third person like a report.
- Open with ONE specific thing you noticed about {company}, in natural words: "Saw you're hiring...", "Congrats on...", "Noticed your enterprise
  plan has SSO...". Never "{company} says...", never small talk or flattery, never point out something they lack.
- Then one plain sentence on why that usually brings security reviews or audit work.
- Then at most ONE Sprinto fact, short.
- End with exactly one short question asking for a 30-minute call, max 12 words. Do not mention any date or time.
- The body must name {company}. 50 to 110 words. No greeting line, no sign-off (code adds them).
- Never state a number unless it appears in EVIDENCE or FACTS. No prices, guarantees, urgency, or competitor names.

Return JSON: {{"subject": "<max 7 words, includes {company}>", "body": "<the email body>",
 "claims": [{{"text": "<sentence that states a fact>", "evidence_id": "<id>"}}], "ask": "<the ask sentence>"}}"""


def build_index(company: Company, contact: Contact | None) -> dict[str, dict]:
    ev = company.evidence or {}
    idx: dict[str, dict] = {}
    if company.headline and (ev.get("stage", {}).get("funding_stage")):
        idx["funding"] = {"text": company.headline, "url": company.source_url, "topic": f"{company.stage or ''} funding raise round"}
    if ev.get("one_liner"):
        idx["about"] = {"text": ev["one_liner"], "url": company.website, "topic": company.name}
    for dim, label in (("compliance_hiring", "hiring compliance role"), ("security_hiring", "hiring security role"),
                       ("enterprise_focus", "sells to enterprise customers"), ("enterprise_sales_hiring", "hiring enterprise sales"),
                       ("jd_compliance", "job post mentions compliance"), ("regulated_data", "handles regulated data"),
                       ("size", "company size employees")):
        d = ev.get(dim) or {}
        if d.get("value") in (True,) or (dim == "size" and d.get("value")):
            for i, e in enumerate(d.get("evidence", [])[:2]):
                idx[f"{dim}{i or ''}"] = {"text": e["text"], "url": e.get("url"), "topic": label}
            if d.get("roles"):
                idx[f"{dim}_roles"] = {"text": "Open roles: " + ", ".join(d["roles"][:3]), "url": (d.get("evidence") or [{}])[0].get("url"),
                                       "topic": label}
    c = ev.get("certified") or {}
    if c.get("status") == "in_progress":
        idx["compliance_status"] = {"text": (c["evidence"] or [{"text": "in progress"}])[0]["text"],
                                    "url": (c["evidence"] or [{}])[0].get("url"), "topic": "certification audit in progress " + " ".join(c["frameworks"])}
    if contact and contact.name:
        idx["contact"] = {"text": f"{contact.name}, {contact.title}", "url": None, "topic": contact.title or ""}
    facts = re.findall(r"^- (F\d+): (.+)$", V.facts_text(), re.M)
    for fid, txt in facts:
        idx[fid] = {"text": txt, "url": "https://sprinto.com", "topic": "Sprinto"}
    return idx


def check_draft(subject: str, body: str, claims: list, idx: dict, company_name: str, others: list[str]) -> list[str]:
    problems = V.check_message(body, corpus="\n".join(v["text"] for v in idx.values()) + "\n" + company_name,
                               max_words=150, min_words=35, other_companies=others)
    if company_name.lower() not in body.lower():
        problems.append("company name missing from body")
    if company_name.lower() not in subject.lower():
        problems.append("company name missing from subject")
    if V.word_count(subject) > 9:
        problems.append("subject too long")
    if not re.search(r"30[- ]?min", body, re.I) and re.search(r"\b(1[05]|20|25|45|60)[- ]?min", body, re.I):
        problems.append("call length must be 30 minutes")
    if re.match(rf"\W*{re.escape(company_name)}(?:'s|\u2019s)?\s+(?:site\s+|website\s+)?(?:says|shows|states|claims|has no|lacks)\b", body, re.I):
        problems.append("opener reads like a report; write to them directly")
    if "?" not in body[-160:]:
        problems.append("must end with one short question")
    prospect_claims = 0
    for c in claims or []:
        if not isinstance(c, dict):
            continue
        src = idx.get(str(c.get("evidence_id", "")))
        if not src:
            problems.append(f"claim cites unknown evidence '{c.get('evidence_id')}'")
            continue
        if not V.claim_supported(str(c.get("text", "")), src["text"], src["topic"] + " " + company_name):
            problems.append(f"claim not supported by its source: \"{str(c.get('text'))[:70]}\"")
        elif not str(c.get("evidence_id")).startswith("F"):
            prospect_claims += 1
    if not prospect_claims:
        problems.append("no grounded, specific fact about the prospect")
    return problems


def template(company: Company, contact: Contact | None, idx: dict) -> tuple[str, str, list]:
    """Deterministic fallback, built only from the strongest evidence."""
    n = company.name
    ev = company.evidence or {}
    claims = []
    if "compliance_hiring_roles" in idx:
        role = ev["compliance_hiring"]["roles"][0]
        opener = f"I saw {n} is hiring a {role}."
        claims.append({"text": opener, "evidence_id": "compliance_hiring_roles"})
    elif "compliance_status" in idx:
        fw = ", ".join(ev["certified"]["frameworks"][:2]) or "a security certification"
        opener = f"Your site says {n} is working on {fw}."
        claims.append({"text": opener, "evidence_id": "compliance_status"})
    elif "enterprise_focus" in idx:
        opener = f"I noticed {n} sells to enterprise customers."
        claims.append({"text": opener, "evidence_id": "enterprise_focus"})
    elif "funding" in idx:
        opener = f"Congrats on the {company.stage} round at {n}."
        claims.append({"text": opener, "evidence_id": "funding"})
    elif "about" in idx:
        opener = f"I was reading about what {n} does: {ev['one_liner'].rstrip('.')}."
        claims.append({"text": ev["one_liner"], "evidence_id": "about"})
    else:
        opener = f"I was looking at {n} and how you sell to businesses."
        claims.append({"text": n, "evidence_id": next(iter(idx), "F1")})
    why = ("Usually that is the point where larger customers start asking for SOC 2 or ISO 27001, and the evidence "
           "collection lands on someone's desk.")
    pitch = "Sprinto automates compliance for SOC 2, ISO 27001, GDPR and HIPAA, and collects the evidence for you."
    claims.append({"text": pitch, "evidence_id": "F1"})
    ask = f"Would a 30-minute call be useful for {n}?"
    return f"{n} and SOC 2", f"{opener} {why}\n\n{pitch}\n\n{ask}", claims


def other_company_names(company_id: int) -> list[str]:
    with session() as s:
        return [n for (n,) in s.execute(select(Company.name).where(Company.id != company_id, Company.icp_fit.is_(True))).all()]


def draft_for(company_id: int, *, regenerate: bool = False) -> Draft | None:
    with session() as s:
        company = s.get(Company, company_id)
        contact = s.scalar(select(Contact).where(Contact.company_id == company_id, Contact.primary.is_(True)).order_by(Contact.id.desc()))
        latest = s.scalar(select(Draft).where(Draft.company_id == company_id).order_by(Draft.version.desc()))
    if latest and not regenerate and latest.status in ("draft", "held", "sent"):
        return latest
    idx = build_index(company, contact)
    ev = company.evidence or {}
    prof = memory.profile(company, ev, contact.tier if contact else None)
    kw = memory.keywords(company, ev)
    learned = memory.retrieve(prof, kw, exclude_company=company_id)
    rules = memory.approved_rules()
    ltxt = ""
    if learned["examples"]:
        ltxt += "\nPAST EMAILS the human sent to similar companies (match the style, never reuse their facts):\n" + \
                "\n---\n".join(learned["examples"][:3]) + "\n"
    if learned["corrections"]:
        ltxt += "\nDON'T REPEAT these mistakes the human corrected:\n- " + "\n- ".join(learned["corrections"]) + "\n"
    if rules:
        ltxt += "\nSTYLE RULES approved by the human:\n- " + "\n- ".join(rules) + "\n"
    evidence_lines = "\n".join(f"[{k}] {v['text']}" for k, v in idx.items() if not k.startswith("F"))
    fact_lines = "\n".join(f"[{k}] {v['text']}" for k, v in idx.items() if k.startswith("F"))
    others = other_company_names(company_id)
    title = contact.title if contact else "the team"
    name = (contact.name if contact and contact.name else "the team")
    prompt = DRAFT_PROMPT.format(name=name, title=title, company=company.name,
                                 evidence=llm.wrap_untrusted("EVIDENCE", evidence_lines), facts=fact_lines,
                                 brief=(contact.brief if contact else {}), learning=ltxt)
    source, problems = "llm", []
    out = llm.ask_json("draft", DRAFT_SYSTEM, prompt, temperature=0.4, validate=_shape,
                       meta={"company": company.name, "contact": name})
    if out:
        subject, body, claims = _clean(out, company.name)
        problems = check_draft(subject, body, claims, idx, company.name, others)
        if problems:
            fix = prompt + "\n\nYour previous draft had these problems, fix them:\n- " + "\n- ".join(problems)
            out2 = llm.ask_json("draft", DRAFT_SYSTEM, fix, temperature=0.3, validate=_shape,
                                meta={"company": company.name, "contact": name, "retry": True})
            if out2:
                s2, b2, c2 = _clean(out2, company.name)
                p2 = check_draft(s2, b2, c2, idx, company.name, others)
                if len(p2) < len(problems):
                    subject, body, claims, problems = s2, b2, c2, p2
    if not out or problems:
        held = problems
        subject, body, claims = template(company, contact, idx)
        t_problems = check_draft(subject, body, claims, idx, company.name, others)
        source = "template"
        problems = t_problems
        if held:
            emit("draft_fallback", f"{company.name}: AI draft blocked ({held[0]}); using the safe template",
                 company_id=company_id, problems=held)
    annotated = [{**c, "quote": idx.get(c.get("evidence_id"), {}).get("text"), "url": idx.get(c.get("evidence_id"), {}).get("url")}
                 for c in claims if isinstance(c, dict)]
    with session() as s:
        v = (s.scalar(select(Draft.version).where(Draft.company_id == company_id).order_by(Draft.version.desc())) or 0) + 1
        d = Draft(company_id=company_id, contact_id=contact.id if contact else None, version=v, subject=subject, body=body,
                  claims=annotated, source=source, status="held" if problems else "draft",
                  held_reason="; ".join(problems) or None, problems=problems, learned_from=learned["why"])
        s.add(d)
        s.flush()
        did = d.id
    emit("drafted", f"Drafted email for {company.name}" + (" (held: " + problems[0] + ")" if problems else ""),
         company_id=company_id, draft_id=did, source=source, learned_from=[w["company_id"] for w in learned["why"]])
    with session() as s:
        return s.get(Draft, did)


def _shape(o) -> str | None:
    if not isinstance(o, dict) or not o.get("subject") or not o.get("body"):
        return "need subject and body"
    if not isinstance(o.get("claims", []), list):
        return "claims must be a list"
    return None


def _clean(o: dict, company: str) -> tuple[str, str, list]:
    subject = str(o["subject"]).strip().replace("\n", " ")
    if company.lower() not in subject.lower():
        subject = f"{company}: {subject}"
    body = str(o["body"]).strip()
    body = re.sub(r"^(hi|hello|hey|dear)\b[^\n]{0,40}\n+", "", body, flags=re.I)
    body = re.sub(r"\n+(best|regards|thanks|cheers|sincerely)[^\n]*(\n.*)?$", "", body, flags=re.I | re.S).strip()
    return subject, body, o.get("claims") or []


def render(body: str, contact_first: str | None) -> str:
    """Greeting and signature are added by code, never by the model."""
    greet = f"Hi {contact_first}," if contact_first else "Hi there,"
    sig = f"Best,\n{settings.sender_name}\n{settings.sender_title}"
    return f"{greet}\n\n{body.strip()}\n\n{sig}"
