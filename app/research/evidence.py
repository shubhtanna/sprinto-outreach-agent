"""The Evidence Map: one dict per company. Every fact = {value, evidence: [{text, url}]}.

Questions (class Evidence Map slide) and the "why now" signals we rank on:
  certified   Already certified?   footer, /security, /trust        1 fetch   unanswered -> not certified, flag
  b2b         B2B SaaS?            hero, /product, /about            1 fetch   unanswered -> manual_review
  stage       Right stage?         /careers, /pricing, /customers    2 fetches unanswered -> keep, lower rank, flag
  size        employees            careers / about / search snippet
  why-now     compliance hiring, SOC 2 in progress, enterprise pull, regulated data, security hiring
Rules: quotes must appear on the page (checked in code); GDPR alone (cookie banners) never means certified;
compliance status only moves up (none < not_mentioned < in_progress < certified); a missing page is evidence.
"""
from __future__ import annotations

import re

from app.constants import COMPETITORS

FRAMEWORKS = {
    "SOC 2": r"soc\s?-?\s?2|soc\s?ii\b",
    "ISO 27001": r"iso[\s/-]*(?:iec[\s-]*)?27001",
    "HIPAA": r"\bhipaa\b",
    "GDPR": r"\bgdpr\b",
    "PCI DSS": r"pci[\s-]?dss",
    "ISO 42001": r"iso[\s/-]*(?:iec[\s-]*)?42001",
}
IN_PROGRESS = re.compile(r"in progress|underway|working (?:towards?|on)|pursuing|undergoing|in the process of|"
                         r"preparing for|expected (?:by|in)|coming soon|on track (?:for|to)", re.I)
CERTIFIED = re.compile(r"certified|certification (?:achieved|obtained)|compliant|attest(?:ation|ed)|audited|"
                       r"type (?:ii|2|i|1) report|soc 2 report|achieved|accredited|successfully completed", re.I)
ENTERPRISE = re.compile(r"\b(enterprise (?:plan|tier|edition|grade|customers|security)|single sign-on|sso\b|saml|scim|"
                        r"fortune 500|audit logs?|role-based access|dedicated (?:account|success) manager|\bsla\b|"
                        r"contact sales|talk to sales|custom pricing)", re.I)
ENTERPRISE_TIER = re.compile(r"\benterprise\b(?:\s+(?:plan|tier|edition))?.{0,80}(?:contact|custom|talk to|sales|"
                             r"sso|saml)", re.I | re.S)
B2B_POS = re.compile(r"\b(for (?:teams|businesses|enterprises|companies|startups|finance teams|hr teams|engineering teams|"
                     r"security teams|developers)|b2b|saas|book a demo|request a demo|get a demo|platform for|"
                     r"api|integrations?|workflow|your (?:team|business|company|customers))\b", re.I)
CONSUMER = re.compile(r"\b(add to cart|shop now|download the app|free shipping|order now|our menu|gift cards?|"
                      r"subscribe & save|buy now|for you and your family)\b", re.I)
SIZE_RANGE = re.compile(r"(\d[\d,]*)\s*(?:-|–|to)\s*(\d[\d,]*)\s+employees", re.I)
SIZE_ONE = re.compile(r"(?:team of|over|more than|nearly|about|approximately)?\s*(\d[\d,]*)\+?\s+"
                      r"(?:employees|people|team members|teammates|staff)\b", re.I)
# On a company's own page "7 people" may be a booking for seven. Only words about its own team count.
SIZE_SITE = re.compile(r"(?:team of|we are|we're|we have|grown to)\s+(?:now |a team of |over |more than |nearly |about |approximately |around )*(\d[\d,]*)\+?\s+(?:\w+ )?(?:employees|people|team members|teammates|staff|colleagues)\b|"
                       r"(\d[\d,]*)\+?\s+(?:full-time )?(?:employees|team members|teammates)\b(?!\s*(?:or (?:more|less|fewer)|per|plan))|(\d[\d,]*)\+?\s+people\s+(?:work|on (?:our|the) team|across|in our)", re.I)
EMAIL = re.compile(r"\b([a-z0-9._%+-]+)@([a-z0-9.-]+\.[a-z]{2,})\b", re.I)
COMPLIANCE_ROLE = re.compile(r"\b(compliance|grc|governance,? risk|risk (?:and|&) compliance|it audit|internal audit|"
                             r"privacy (?:officer|manager|lead|counsel|analyst|engineer)|data protection|\bdpo\b|"
                             r"security assurance|trust (?:and|&) (?:safety|assurance)|third[- ]party risk|vendor risk)\b", re.I)
SECURITY_ROLE = re.compile(r"\b(ciso|chief (?:information )?security|security (?:engineer|officer|manager|lead|analyst|"
                           r"architect|operations)|head of security|infosec|appsec|devsecops|cloud security|"
                           r"it (?:manager|administrator|admin|operations))\b", re.I)
ENT_SALES_ROLE = re.compile(r"\b(enterprise (?:account|sales|ae)|account executive|strategic accounts|sales director|"
                            r"head of sales|vp,? sales|solutions engineer|sales engineer)\b", re.I)
JD_COMPLIANCE = re.compile(r"soc\s?2|iso\s?27001|hipaa|security questionnaires?|vendor security review|audit readiness|"
                           r"compliance (?:program|framework)", re.I)
REGULATED = {
    "Healthcare (HIPAA)": r"\b(patients?|clinical|hospitals?|healthcare|ehr|phi\b|hipaa|health records)\b",
    "Financial services": r"\b(banks?|banking|payments?|lending|loans?|fintech|insurance|wealth|card issuing|kyc)\b",
    "HR & employee data": r"\b(payroll|hris|employee data|people ops|workforce|benefits administration|hr platform)\b",
    "Public sector": r"\b(government|public sector|federal|municipal|govtech)\b",
}
TRUST_PROVIDER = re.compile(r"(?:powered by|hosted by|trust center by|built with|trust portal by)\s+"
                            r"(sprinto|vanta|drata|secureframe|safebase|whistic|conveyor|thoropass)", re.I)
COMPETITOR_COPY = re.compile(r"compliance automation (?:platform|software)|automate (?:your )?(?:soc ?2|iso ?27001|compliance)|"
                             r"get (?:soc ?2|iso ?27001) (?:compliant|certified) in", re.I)


def new_map(stage: str | None = None, headline: str | None = None, source_url: str | None = None) -> dict:
    ev = {
        "certified": {"value": None, "status": None, "frameworks": [], "provider": None, "evidence": []},
        "b2b": {"value": None, "evidence": []},
        "stage": {"value": stage, "funding_stage": stage, "open_roles": None, "enterprise_tier": None,
                  "evidence": [{"text": headline[:300], "url": source_url}] if stage and headline else []},
        "size": {"value": None, "evidence": []},
        "compliance_hiring": {"value": None, "roles": [], "evidence": []},
        "security_hiring": {"value": None, "roles": [], "evidence": []},
        "enterprise_sales_hiring": {"value": None, "roles": [], "evidence": []},
        "jd_compliance": {"value": None, "evidence": []},
        "enterprise_focus": {"value": None, "evidence": []},
        "regulated_data": {"value": None, "areas": [], "evidence": []},
        "competitor": {"value": False, "evidence": []},
        "sprinto_customer": {"value": False, "evidence": []},
        "one_liner": None,
        "people": [],
        "emails": [],
        "checked": [],
        "fetches": {"certified": 0, "b2b": 0, "stage": 0},
    }
    return ev


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def quote_on_page(quote: str, page_text: str) -> bool:
    q = norm(quote).strip(" .\"'")
    return bool(q) and len(q) >= 8 and q in norm(page_text)


def snippet(text: str, m: re.Match, width: int = 110) -> str:
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    while a > 0 and not text[a - 1].isspace():        # whole words only
        a += 1
    while b < len(text) and not text[b].isspace():
        b -= 1
    a, b = min(a, m.start()), max(b, m.end())
    s = text[a:b].replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()[:300]


def add_quote(dim: dict, text: str | None, url: str) -> None:
    if text and len(dim["evidence"]) < 4 and not any(e["text"] == text[:300] for e in dim["evidence"]):
        dim["evidence"].append({"text": text[:300], "url": url})


def set_bool(dim: dict, value, text, url) -> None:
    """True overrides; False only fills unknown; None never overwrites."""
    if value is True:
        if dim["value"] is not True:
            dim["evidence"] = []
        dim["value"] = True
        add_quote(dim, text, url)
    elif value is False and dim["value"] is None:
        dim["value"] = False
        add_quote(dim, text, url)


_RANK = {None: 0, "not_mentioned": 1, "in_progress": 2, "certified": 3}


CORE = {"SOC 2", "ISO 27001"}


def merge_certification(ev: dict, status: str | None, frameworks: list[str], text: str | None, url: str) -> None:
    """Only SOC 2 or ISO 27001 means "already has what Sprinto sells". A company with just GDPR, HIPAA or card security still needs them."""
    c = ev["certified"]
    if status == "certified" and frameworks and not CORE & set(frameworks):
        status = "not_mentioned"
    for f in frameworks:
        if f not in c["frameworks"]:
            c["frameworks"].append(f)
    if _RANK.get(status, 0) > _RANK.get(c["status"], 0):
        c["status"] = status
        c["evidence"] = []
        add_quote(c, text, url)
    elif status and status == c["status"]:
        add_quote(c, text, url)
    c["value"] = True if c["status"] == "certified" else (False if c["status"] in ("in_progress", "not_mentioned") else None)


def extract_rules(ev: dict, text: str, url: str, kind: str, company: str = "") -> None:
    """Deterministic extractors; always run. kind = home|security|trust|careers|pricing|about|product|customers|ats|search"""
    low = text.lower()
    # --- certification
    found = []
    for name, pat in FRAMEWORKS.items():
        for m in re.finditer(pat, low):
            ctx = low[max(0, m.start() - 100): m.end() + 100]
            if name == "GDPR" and not re.search(r"certified|attest|audited", ctx):
                continue                       # cookie banners mention GDPR; not a certification
            if re.search(r"customers?|clients?|help(?:s|ing)? (?:you|teams|companies)", ctx) and kind not in ("security", "trust"):
                if re.search(r"help(?:s|ing)?\b.{0,30}(?:customers?|clients?|you|teams|companies)", ctx) or not re.search(r"\bwe\b|\bour\b|\bis\b", ctx):
                    continue                   # talking about customers' compliance, not their own
            status = "in_progress" if IN_PROGRESS.search(ctx) else ("certified" if (CERTIFIED.search(ctx) or kind in ("security", "trust")) else None)
            if status:
                found.append((name, status, snippet(text, m)))
    for name, status, snip in found:
        merge_certification(ev, status, [name], snip, url)
    if kind in ("security", "trust") and not found:
        merge_certification(ev, "not_mentioned", [], f"No certification named on the {kind} page", url)
    m = TRUST_PROVIDER.search(text)
    if m:
        prov = m.group(1).title()
        ev["certified"]["provider"] = prov
        if prov.lower() == "sprinto":
            ev["sprinto_customer"] = {"value": True, "evidence": [{"text": snippet(text, m), "url": url}]}
    # --- competitor (their product IS compliance automation)
    if kind in ("home", "product", "about"):
        m = COMPETITOR_COPY.search(text[:6000])
        if m:
            ev["competitor"] = {"value": True, "evidence": [{"text": snippet(text, m), "url": url}]}
    # --- B2B vs consumer
    if kind in ("home", "about", "product") and not ev["b2b"].get("by_model"):
        pos = len(B2B_POS.findall(text[:8000]))
        neg = len(CONSUMER.findall(text[:8000]))
        if neg >= 2 and neg > pos:
            m = CONSUMER.search(text)
            set_bool(ev["b2b"], False, snippet(text, m) if m else None, url)
        elif pos >= 3 and pos > 2 * neg:
            m = B2B_POS.search(text)
            set_bool(ev["b2b"], True, snippet(text, m) if m else None, url)
    # --- enterprise
    hits = list(ENTERPRISE.finditer(text[:20000]))
    if len(hits) >= 2:
        set_bool(ev["enterprise_focus"], True, snippet(text, hits[0]), url)
    elif kind == "pricing" and not hits:
        set_bool(ev["enterprise_focus"], False, "No enterprise plan or SSO on the pricing page", url)
    if kind == "pricing":
        m = ENTERPRISE_TIER.search(text)
        if m:
            ev["stage"]["enterprise_tier"] = True
            add_quote(ev["stage"], snippet(text, m), url)
    # --- regulated data
    for area, pat in REGULATED.items():
        ms = list(re.finditer(pat, low))
        if len(ms) >= 2 and area not in ev["regulated_data"]["areas"]:
            ev["regulated_data"]["areas"].append(area)
            set_bool(ev["regulated_data"], True, snippet(text, ms[0]), url)
    # --- size
    m = SIZE_RANGE.search(text)
    if m:
        lo, hi = int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
        set_size_range(ev, lo, hi, snippet(text, m), url)
    else:
        for m in SIZE_SITE.finditer(text):
            n = int(next(g for g in m.groups() if g).replace(",", ""))
            if 3 <= n <= 200000:
                set_size(ev, n, snippet(text, m), url)
                break
    # --- emails on own domain
    for m in EMAIL.finditer(text):
        e = m.group(0).lower()
        if e not in ev["emails"] and len(ev["emails"]) < 10:
            ev["emails"].append(e)
    # --- careers pages: job-looking lines
    if kind == "careers":
        roles = [ln.strip() for ln in text.split("\n") if 6 <= len(ln.strip()) <= 90
                 and re.search(r"\b(engineer|manager|lead|analyst|director|head|specialist|executive|designer|"
                               r"scientist|officer|architect|associate|intern|developer|representative)\b", ln, re.I)]
        apply_jobs(ev, roles[:60], url, authoritative=False, page_text=text)


def set_size(ev: dict, n: int, text: str, url: str) -> None:
    if ev["size"]["value"] is None:
        ev["size"]["value"] = n
        add_quote(ev["size"], text, url)


def set_size_range(ev: dict, lo: int, hi: int, text: str, url: str, official: bool = False) -> None:
    """official = the company's own LinkedIn page. It beats whatever number was seen on a website."""
    if ev["size"]["value"] is None or official:
        ev["size"].update(value=(lo + hi) // 2, range=[lo, hi], evidence=[] if official else ev["size"]["evidence"])
        add_quote(ev["size"], text, url)


def size_label(ev: dict) -> str | None:
    r = ev["size"].get("range")
    return f"{r[0]}-{r[1]} staff" if r else f"{ev['size']['value']} staff" if ev["size"]["value"] else None


def clean_title(t: str) -> str:
    """'Security Architect at NetBox Labs - United States' -> 'Security Architect'"""
    return re.split(r"\s+(?:at|in|@)\s+|\s[|\u2013\u2014\u00b7-]\s|\s+jobs?\b|,\s", t.strip(), maxsplit=1, flags=re.I)[0].strip() or t.strip()


def apply_jobs(ev: dict, titles: list[str], url: str, *, authoritative: bool, page_text: str = "",
               descriptions: list[str] | None = None, links: dict | None = None) -> None:
    if authoritative or len(titles) >= 3:
        cur = ev["stage"]["open_roles"] or 0
        ev["stage"]["open_roles"] = max(cur, len(titles))
        if len(titles) >= 5:
            add_quote(ev["stage"], f"{len(titles)} open roles listed", url)
    titles = [clean_title(t) for t in titles] if url and "linkedin" in url or not authoritative and len(titles) < 8 and not page_text else titles
    for dim, pat in (("compliance_hiring", COMPLIANCE_ROLE), ("security_hiring", SECURITY_ROLE),
                     ("enterprise_sales_hiring", ENT_SALES_ROLE)):
        hits = [t for t in titles if pat.search(t) and not (dim == "security_hiring" and COMPLIANCE_ROLE.search(t))]
        if hits:
            d = ev[dim]
            for h in hits:
                if h not in d["roles"] and len(d["roles"]) < 10:
                    d["roles"].append(h)
            set_bool(d, True, f"Open role: {hits[0]}", (links or {}).get(hits[0], url))
        elif authoritative or len(titles) >= 3:
            set_bool(ev[dim], False, f"{len(titles)} open roles checked, none matching", url)
    for desc in descriptions or []:
        m = JD_COMPLIANCE.search(desc or "")
        if m:
            set_bool(ev["jd_compliance"], True, snippet(desc, m), url)
            break


def merge_llm(ev: dict, out: dict, page_text: str, url: str, kind: str) -> list[str]:
    """Merge an LLM page extraction. A quote that is not on the page is rejected (anti-hallucination)."""
    rejected: list[str] = []

    def q(x):
        t = (x or "").strip() if isinstance(x, str) else ""
        if t and not quote_on_page(t, page_text):
            rejected.append(t[:80])
            return None
        return t or None

    if not isinstance(out, dict):
        return rejected
    if out.get("one_liner") and not ev["one_liner"]:
        ev["one_liner"] = str(out["one_liner"])[:160]
    b = out.get("b2b") or {}
    pt = out.get("product_type") or {}
    if isinstance(pt, dict) and pt.get("value") in ("hardware", "services", "consumer"):
        b = {"value": False, "quote": pt.get("quote") or ""}        # sold to businesses, but not software
    if isinstance(b, dict) and b.get("value") in (True, False) and not ev["b2b"].get("by_model"):
        quote = q(b.get("quote"))
        if kind in ("home", "about", "product"):       # the model read the page; that beats counting words, and later pages
            if quote:
                ev["b2b"] = {"value": b["value"], "evidence": [{"text": quote[:300], "url": url}], "by_model": True}
            elif b["value"] is False:                  # it says "not software" but gave no usable quote: a person decides
                ev["b2b"] = {"value": None, "evidence": [], "by_model": True}
        elif quote:
            set_bool(ev["b2b"], b["value"], quote, url)
    c = out.get("certification") or {}
    if isinstance(c, dict) and c.get("status") in ("certified", "in_progress"):
        quote = q(c.get("quote"))
        fws = [f for f in (c.get("frameworks") or []) if f in FRAMEWORKS]
        if quote and fws and not (fws == ["GDPR"] and c["status"] == "certified" and "certif" not in quote.lower()):
            merge_certification(ev, c["status"], fws, quote, url)
    if out.get("is_compliance_vendor") is True:
        quote = q(out.get("vendor_quote"))
        if quote:
            ev["competitor"] = {"value": True, "evidence": [{"text": quote, "url": url}]}
    e = out.get("enterprise") or {}
    if isinstance(e, dict) and e.get("value") is True:
        quote = q(e.get("quote"))
        if quote:
            set_bool(ev["enterprise_focus"], True, quote, url)
    s = out.get("employees")
    if isinstance(s, dict) and isinstance(s.get("value"), (int, float)) and s["value"] > 0:
        quote = q(s.get("quote"))
        if quote and SIZE_SITE.search(quote):
            set_size(ev, int(s["value"]), quote, url)
    f = out.get("funding_stage")
    if isinstance(f, dict) and f.get("value") in ("Seed", "Series A", "Series B", "Series C", "Series D+", "Public"):
        quote = q(f.get("quote"))
        if quote and not ev["stage"]["funding_stage"]:
            ev["stage"]["funding_stage"] = f["value"]
            ev["stage"]["value"] = f["value"]
            add_quote(ev["stage"], quote, url)
    rd = out.get("regulated_data") or {}
    if isinstance(rd, dict):
        quote = q(rd.get("quote"))
        for a in rd.get("areas") or []:
            if a in REGULATED and quote and a not in ev["regulated_data"]["areas"]:
                ev["regulated_data"]["areas"].append(a)
                set_bool(ev["regulated_data"], True, quote, url)
    for p in (out.get("people") or [])[:8]:
        if isinstance(p, dict) and p.get("name") and p.get("title"):
            add_person(ev, p["name"], p["title"], url, page_text)
    return rejected


def add_person(ev: dict, name: str, title: str, url: str, page_text: str = "") -> None:
    name, title = name.strip()[:80], title.strip()[:120]
    if page_text and name.lower() not in page_text.lower():
        return
    if any(x["name"].lower() == name.lower() for x in ev["people"]):
        return
    ev["people"].append({"name": name, "title": title, "url": url})


PERSON_LINE = re.compile(r"^([A-Z][a-z]+(?:[ '-][A-Z][a-z]+){1,2})\s*[,|–—-]\s*(.{3,80})$")


def extract_people(ev: dict, text: str, url: str) -> None:
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    for i, ln in enumerate(lines[:3000]):
        m = PERSON_LINE.match(ln)
        if m:
            add_person(ev, m.group(1), m.group(2), url)
        elif re.match(r"^[A-Z][a-z]+(?: [A-Z][a-z]+){1,2}$", ln) and i + 1 < len(lines):
            nxt = lines[i + 1]
            if re.search(r"\b(ceo|cto|founder|co-founder|chief|head|vp|director|ciso|officer)\b", nxt, re.I) and len(nxt) < 80:
                add_person(ev, ln, nxt, url)


def is_competitor_name(name: str) -> bool:
    n = name.lower().strip()
    return any(n == c or n.startswith(c + " ") for c in COMPETITORS)
