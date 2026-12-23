"""DP1 Shortlist-match: does this company match the ICP? Code decides; the evidence map supplies facts.

ICP document -> conditions -> partitions (class slide):
  Funding stage : Series A-C (pass) | outside A-C: Seed, D+, public (reject) | missing (keep, flag, lower rank)
  Size          : within 50-200 (pass) | just outside, 35-49 / 201-300 (soft-accept, "near-band")
                  | far outside (soft-reject) | missing (keep, flag)
  B2B SaaS      : yes (pass) | no (reject) | missing/unclear (manual_review)
  Certified     : yes (reject: already has what we sell) | no (pass) | missing/unclear (treat as not, flag)
Also rejected: competitors and existing Sprinto customers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.research.evidence import size_label
from app.constants import (REASON_CERTIFIED, REASON_COMPETITOR, REASON_CUSTOMER, REASON_NOT_B2B, REASON_SIZE,
                           REASON_SIGNS, REASON_STAGE, SIZE_BAND, SIZE_SOFT)

STAGE_OK = ("Series A", "Series B", "Series C")
STAGE_OUT = ("Seed", "Pre-seed", "Series D+", "Public", "Other")


@dataclass
class Facts:
    stage: str | None = None            # Series A/B/C, Seed, Series D+, Public, None
    employees: int | None = None
    size_range: tuple[int, int] | None = None   # e.g. LinkedIn's "51-200 employees"
    b2b: bool | None = None
    certified: bool | None = None
    competitor: bool = False
    sprinto_customer: bool = False
    stage_signal: bool = False          # 5+ open roles or an enterprise tier (answers "right stage?" without a round)


@dataclass
class Decision:
    shortlisted: bool
    status: str                          # qualified | dropped | manual_review
    reason: str | None = None            # exact reason string on rejection
    flags: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # human-readable reasoning, incl. "near-band"
    rank_penalty: int = 0

    @property
    def reasoning(self) -> str:
        return " ".join(self.notes)


def size_partition(n: int | None, rng=None) -> str:
    """A published range is only rejected when all of it is far outside: "11-50" may well be 45 people."""
    if rng:
        if rng[0] >= SIZE_BAND[0] and rng[1] <= SIZE_BAND[1]:
            return "within"
        return "near_band" if rng[0] <= SIZE_SOFT[1] and rng[1] >= SIZE_SOFT[0] else "far_outside"
    if n is None:
        return "missing"
    lo, hi = SIZE_BAND
    slo, shi = SIZE_SOFT
    if lo <= n <= hi:
        return "within"
    if slo <= n < lo or hi < n <= shi:
        return "near_band"
    return "far_outside"


def decide(f: Facts) -> Decision:
    notes: list[str] = []
    flags: list[str] = []
    penalty = 0
    # hard disqualifiers first (short-circuit order mirrors the Evidence Map)
    if f.certified is True:
        return Decision(False, "dropped", REASON_CERTIFIED,
                        notes=["Already holds a certification, so it already has what Sprinto sells."])
    if f.competitor:
        return Decision(False, "dropped", REASON_COMPETITOR, notes=["Sells compliance automation itself."])
    if f.sprinto_customer:
        return Decision(False, "dropped", REASON_CUSTOMER, notes=["Trust centre is powered by Sprinto."])
    if f.b2b is False:
        return Decision(False, "dropped", REASON_NOT_B2B, notes=["The main product is not software sold to businesses."])
    if f.stage in STAGE_OUT:
        return Decision(False, "dropped", REASON_STAGE, notes=[f"Funding stage is {f.stage}, outside Series A-C."])
    part = size_partition(f.employees, f.size_range)
    shown = f"{f.size_range[0]}-{f.size_range[1]}" if f.size_range else str(f.employees)
    if part == "far_outside":
        lo, hi = SIZE_BAND
        side = "above" if (f.employees or 0) > hi else "below"
        return Decision(False, "dropped", REASON_SIZE,
                        notes=[f"{shown} employees is far {side} the {lo}-{hi} band; soft judgement still has "
                               f"a limit, this is not close enough."])
    # unclear B2B -> a human decides (never silently kept or dropped)
    if f.b2b is None:
        return Decision(False, "manual_review", None, flags=["b2b_unclear"],
                        notes=["Could not tell from the site who buys the product; needs a human."])
    # passes; record soft judgements and missing data
    if f.stage in STAGE_OK:
        notes.append(f"{f.stage}, inside Series A-C.")
    elif f.stage_signal:
        notes.append("No round named, but hiring/pricing signals show a growth-stage company.")
    else:
        flags.append("stage_unknown")
        penalty += 10
        notes.append("Funding stage not found; kept at a lower rank and flagged.")
    if part == "within":
        notes.append(f"{shown} employees, inside the {SIZE_BAND[0]}-{SIZE_BAND[1]} band.")
    elif part == "near_band":
        lo, hi = SIZE_BAND
        notes.append(f"{shown} employees is near-band: " + ("the published range overlaps the edge of " if f.size_range else "just outside ") +
                     f"{lo}-{hi} but reasonably close, so it is accepted on the soft boundary.")
        flags.append("size_near_band")
        penalty += 3
    else:
        flags.append("size_unknown")
        penalty += 5
        notes.append("Company size not found; not rejected for size, flagged.")
    if f.certified is None:
        flags.append("certification_unverified")
        notes.append("No certification found on the pages read; treated as not certified and flagged.")
    else:
        notes.append("Not yet certified.")
    return Decision(True, "qualified", None, flags, notes, penalty)


def facts_from_evidence(ev: dict, stage_hint: str | None = None) -> Facts:
    st = ev.get("stage", {})
    stage = st.get("funding_stage") or stage_hint
    return Facts(
        stage=stage,
        employees=ev.get("size", {}).get("value"),
        size_range=tuple(ev["size"]["range"]) if ev.get("size", {}).get("range") else None,
        b2b=ev.get("b2b", {}).get("value"),
        certified=ev.get("certified", {}).get("value"),
        competitor=bool(ev.get("competitor", {}).get("value")),
        sprinto_customer=bool(ev.get("sprinto_customer", {}).get("value")),
        stage_signal=(st.get("open_roles") or 0) >= 5 or bool(st.get("enterprise_tier")),
    )


# --------------------------------------------------------------------------- ranking ("why now")

WEIGHTS = {
    "compliance_hiring": (25, "Hiring for compliance/GRC"),
    "certification_in_progress": (20, "Compliance work underway, not yet certified"),
    "jd_compliance": (8, "Job posts mention SOC 2 / ISO / audits"),
    "enterprise_focus": (15, "Sells to enterprises (enterprise plan, SSO, contact sales)"),
    "enterprise_sales_hiring": (6, "Hiring enterprise sales"),
    "security_hiring": (8, "Hiring security/IT"),
    "regulated_data": (10, "Handles regulated data"),
    "stage_known": (5, "Funding stage confirmed"),
    "size_in_band": (3, "Size inside the 50-200 band"),
}


# A quote has to say the thing it is used for. "Get a demo" does not show enterprise customers, and a product that "is next" doesn't exist yet.
SAYS_ENTERPRISE = re.compile(r"enterprise|\bsso\b|saml|single sign-on|fortune \d|global 2000|(?:contact|talk to) (?:our )?sales|(?:world'?s?|’s) largest|large (?:companies|organi[sz]ations)|public companies", re.I)
SAYS_REGULATED = re.compile(r"health|hipaa|patient|clinic|medical|financ|bank|lend|mortgage|insur|payment|pagament|money|payroll|\bhr\b|employee|public sector|government|"
                            r"sensitive|personal data|\bpii\b|crypto|trading|stocks|tax|account", re.I)
NOT_YET = re.compile(r"\b(?:is|are|coming) (?:next|soon)\b|\bcoming\b.{0,12}\b(?:soon|20\d\d)\b|\bwaitlist\b|\bwill (?:launch|offer|support)\b|without enterprise", re.I)
MIN_SIGNS = 2
NOT_A_JOB = re.compile(r"\bsalar(?:y|ies)\b|\binterview\b", re.I)            # a salary page is not an open role
# These say its customers or its data need protecting. Hiring sales people or having an enterprise plan alone does not.
STRONG = {"compliance_hiring", "certification_in_progress", "jd_compliance", "security_hiring", "regulated_data"}
STRONG_MOMENTS = {"big_customer", "asked_for_proof"}


def _proven(ev: dict, dim: str, says: re.Pattern) -> bool:
    return ev[dim]["value"] is True and any(says.search(t) and not NOT_YET.search(t) for t in (str(e.get("text") or "") for e in ev[dim].get("evidence", [])))


def signs(ev: dict) -> list[str]:
    """Buying signs that are actually shown by the evidence. Stage and size are the basics, not signs."""
    if not (ev or {}).get("certified"):
        return []                                      # not researched yet
    def hiring(dim: str) -> bool:
        roles = ev[dim].get("roles") or []
        return ev[dim]["value"] is True and (not roles or any(not NOT_A_JOB.search(r) for r in roles))
    found = {"compliance_hiring": hiring("compliance_hiring"), "certification_in_progress": ev["certified"]["status"] == "in_progress",
             "jd_compliance": ev["jd_compliance"]["value"] is True, "enterprise_focus": _proven(ev, "enterprise_focus", SAYS_ENTERPRISE),
             "enterprise_sales_hiring": hiring("enterprise_sales_hiring"), "security_hiring": hiring("security_hiring"),
             "regulated_data": _proven(ev, "regulated_data", SAYS_REGULATED)}
    return [k for k, v in found.items() if v]


def moments(ev: dict) -> list[dict]:
    """Reasons found by the second look (app/research/secondlook.py)."""
    return ((ev or {}).get("second_look") or {}).get("moments") or []


def strong(ev: dict) -> bool:
    """At least one reason is about security, sensitive data or a big customer, not only about sales."""
    return bool(STRONG & set(signs(ev)) or any(m["kind"] in STRONG_MOMENTS for m in moments(ev)))


def qualify(ev: dict, stage: str | None = None) -> Decision:
    """The rules, then two honest shades: a fit that rests only on sales signs says "please check", and a company outside only the size or
    the funding stage but with strong reasons is shown to a person instead of being lost."""
    d = _qualify(ev, stage)
    if d.shortlisted and not strong(ev):
        d.flags.append("please_check")
        d.notes.append("Please check: its reasons are only about sales, not about security or data.")
    if d.reason in (REASON_SIZE, REASON_STAGE) and len(signs(ev)) + len(moments(ev)) >= MIN_SIGNS and strong(ev) and facts_from_evidence(ev, stage).b2b and _only_one_miss(ev, stage):
        d = Decision(False, "manual_review", d.reason, ["please_check"], [*d.notes, "It has strong reasons to buy, so a person decides."])
    if d.status == "manual_review" and (ev or {}).get("accepted"):
        d = Decision(True, "qualified", None, ["accepted_by_you"], [*d.notes, "You accepted it."])
    return d


def _only_one_miss(ev: dict, stage: str | None) -> bool:
    f = facts_from_evidence(ev, stage)
    return (f.stage in STAGE_OUT) != (size_partition(f.employees, f.size_range) == "far_outside")


def _qualify(ev: dict, stage: str | None = None) -> Decision:
    """The basics first, then at least two proven reasons to need Sprinto now: buying signs, or moments found by the second look. A missing size or stage never counts against a company here."""
    d = decide(facts_from_evidence(ev, stage))
    n, extra = len(signs(ev)), moments(ev)
    if d.shortlisted and n + len(extra) < MIN_SIGNS:
        return Decision(False, "dropped", REASON_SIGNS, d.flags, [f"Matches the basics, but only {n + len(extra)} proven reason{'' if n + len(extra) == 1 else 's'} to buy now; at least {MIN_SIGNS} are needed."], d.rank_penalty)
    if d.shortlisted and n < MIN_SIGNS:
        d.flags.append("second_look")
        d.notes.append("Low score, but the second look found: " + "; ".join(m["label"].lower() for m in extra) + ".")
    return d


def score(ev: dict, decision: Decision) -> tuple[float, list[str]]:
    pts, reasons = 0.0, []

    def add(key, cond):
        nonlocal pts
        if cond:
            p, label = WEIGHTS[key]
            pts += p
            reasons.append(label)

    found = signs(ev)
    for key in WEIGHTS:
        add(key, key in found)
    add("stage_known", bool(ev["stage"].get("funding_stage")))
    add("size_in_band", size_partition(ev["size"]["value"], ev["size"].get("range")) == "within")
    return max(0.0, pts - decision.rank_penalty), reasons


def why_fit(name: str, ev: dict, decision: Decision) -> tuple[str, list[dict]]:
    """One line for the Live page + the source links behind it."""
    parts, sources = [], []
    st = ev["stage"].get("funding_stage")
    if st:
        parts.append(st)
    if ev["one_liner"]:
        parts.append(ev["one_liner"].rstrip("."))
    if ev["size"]["value"]:
        parts.append(size_label(ev))
    if ev["compliance_hiring"]["value"] and ev["compliance_hiring"]["roles"]:
        parts.append(f"hiring a {ev['compliance_hiring']['roles'][0]}")
    if ev["certified"]["status"] == "in_progress":
        parts.append(f"{', '.join(ev['certified']['frameworks']) or 'certification'} in progress")
    elif ev["certified"]["value"] is not True:
        parts.append("no SOC 2 found on its site")
    if "enterprise_focus" in signs(ev):
        parts.append("selling to enterprises")
    if ev["regulated_data"]["areas"]:
        parts.append(ev["regulated_data"]["areas"][0].split(" (")[0].lower() + " data")
    for dim in ("stage", "compliance_hiring", "certified", "enterprise_focus", "size", "b2b", "regulated_data"):
        for e in ev[dim].get("evidence", [])[:1]:
            if e.get("url") and e["url"].startswith("http") and not any(s["url"] == e["url"] for s in sources):
                sources.append({"url": e["url"], "label": _label(dim)})
    return ", ".join(parts)[:240] + ".", sources[:4]


def _label(dim: str) -> str:
    return {"stage": "funding news", "compliance_hiring": "job post", "certified": "trust page",
            "enterprise_focus": "pricing page", "size": "company page", "b2b": "website",
            "regulated_data": "website"}.get(dim, "source")


# --------------------------------------------------------------------------- the whole answer, for the "why?" window

SHOW = {"compliance_hiring": ("compliance_hiring", "Hiring for compliance"), "certification_in_progress": ("certified", "SOC 2 or ISO work has started"),
        "enterprise_focus": ("enterprise_focus", "Sells to enterprises"), "regulated_data": ("regulated_data", "Handles regulated data"),
        "jd_compliance": ("jd_compliance", "Job posts mention SOC 2, ISO or audits"), "security_hiring": ("security_hiring", "Hiring for security or IT"),
        "enterprise_sales_hiring": ("enterprise_sales_hiring", "Hiring enterprise sales"), "stage_known": ("stage", "Funding round confirmed"),
        "size_in_band": ("size", "Team size inside 50-200")}


def explain(ev: dict, stage: str | None = None) -> dict:
    """Every check and every point, worked out by the same rules that made the decision."""
    f = facts_from_evidence(ev, stage)
    d = qualify(ev, stage)
    total, got = score(ev, d)
    found, extra = signs(ev), moments(ev)
    lo, hi = SIZE_BAND
    part = size_partition(f.employees, f.size_range)
    shown = f"{f.size_range[0]}-{f.size_range[1]} people" if f.size_range else f"{f.employees} people"
    checks = [
        ("Series A, B or C", *(("pass", f.stage) if f.stage in STAGE_OK else ("fail", f.stage) if f.stage in STAGE_OUT else
                               ("pass", "No round named, but its hiring or pricing shows a growing company") if f.stage_signal else ("unknown", "Round not found, so it is kept lower down"))),
        (f"About {lo}-{hi} people", *{"within": ("pass", shown), "near_band": ("pass", f"{shown}, close enough to {lo}-{hi}"), "far_outside": ("fail", f"{shown}, too far from {lo}-{hi}"),
                                      "missing": ("unknown", "Size not found. A missing fact is never a reason to reject")}[part]),
        ("Sells software to businesses", *(("pass", "Yes, checked twice: that is what customers pay for" if ev.get("product_checked") == "software" else "Yes, from its website") if f.b2b else ("fail", "No") if f.b2b is False else ("unknown", "Not clear, so a person decides"))),
        ("Not certified yet", *(("fail", "Already certified, so it already has what Sprinto sells") if f.certified else ("pass", "Certification work has started but is not finished" if ev["certified"]["status"] == "in_progress" else "No certificate on its site, its trust page or Google") if f.certified is not True and (ev["certified"].get("searched") or ev["certified"]["status"] == "in_progress") else
                                ("unknown", "No certificate found on the pages it read"))),
        ("Not a competitor", *(("fail", "Sells compliance software itself") if f.competitor else ("pass", "No sign of it"))),
        ("Not already a Sprinto customer", *(("fail", "Sprinto's own site or its trust page says it is a customer") if f.sprinto_customer else ("pass", "No sign of it"))),
        (f"At least {MIN_SIGNS} proven reasons to buy now", "pass" if len(found) + len(extra) >= MIN_SIGNS else "fail",
         f"{len(found)} of 7 buying signs" + (f", plus {len(extra)} from the second look" if extra else ", and the second look found nothing more" if ev.get("second_look") else ""))]
    points = []
    for key, (dim, label) in SHOW.items():
        mx, name = WEIGHTS[key]
        says = {"enterprise_focus": SAYS_ENTERPRISE, "regulated_data": SAYS_REGULATED}.get(key)
        e = next((x for x in (ev.get(dim) or {}).get("evidence", []) if str(x.get("url") or "").startswith("http") and
                  (says is None or says.search(x.get("text") or "") and not NOT_YET.search(x.get("text") or ""))), {}) if name in got else {}
        points.append({"sign": key not in ("stage_known", "size_in_band"), "label": label, "got": mx if name in got else 0, "max": mx, "quote": (e.get("text") or "")[:160], "url": e.get("url")})
    held = next((e for e in ev["certified"].get("evidence", []) if e.get("text")), {}) if f.certified else {}
    minus = [{"label": t, "points": n} for k, t, n in (("stage_unknown", "Funding round not found", 10), ("size_unknown", "Team size not found", 5), ("size_near_band", f"Team size only close to {lo}-{hi}", 3)) if k in d.flags]
    return {"fit": d.shortlisted, "status": d.status, "reason": d.reason, "checks": [{"name": n, "result": r, "text": t, **({"quote": held["text"][:160], "url": held.get("url")} if held and n == "Not certified yet" else {})} for n, r, t in checks],
            "strong": strong(ev), "accepted": "accepted_by_you" in d.flags, "second_look": ev.get("second_look"), "saved": "second_look" in d.flags,
            "signs": len(found), "points": points, "minus": minus, "total": total, "max": sum(p for p, _ in WEIGHTS.values())}
