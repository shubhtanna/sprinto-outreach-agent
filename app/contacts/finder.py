"""Step 4: find the right person. Role ladder: compliance leader -> security leader -> CTO -> CEO -> published inbox.
Sources: Hunter.io (cached, credit-protected), people named on the company's own pages, search snippets.
Customers quoted in testimonials and former employees are never chosen."""
from __future__ import annotations

import re
import unicodedata

import httpx

from app import costs
from app.config import settings
from app.db import ApiCache, Contact, session
from app.research import fetch as F
from app.research.search import mentions, search
from app.tools import ItemError, call_tool, raise_for

TIERS = [
    (1, "Compliance leader", re.compile(r"chief compliance officer|\bcco\b|head of (?:compliance|grc|risk|privacy)|"
                                        r"(?:vp|vice president|director)\b.{0,20}(?:compliance|grc|risk)|"
                                        r"compliance (?:lead|manager|officer)|grc (?:lead|manager)|privacy officer|\bdpo\b", re.I)),
    (2, "Security leader", re.compile(r"chief information security officer|\bciso\b|chief security officer|security officer|"
                                      r"head of (?:information )?security|(?:vp|vice president|director)\b.{0,20}security|"
                                      r"security (?:lead|manager)", re.I)),
    (3, "CTO", re.compile(r"chief technology officer|\bcto\b|(?:vp|vice president|head) of engineering", re.I)),
    (4, "CEO", re.compile(r"chief executive officer|\bceo\b|co-?founder|\bfounder\b", re.I)),
]
EXACT = re.compile(r"^(?:chief compliance officer|head of compliance|ciso|chief information security officer|"
                   r"head of security|cto|chief technology officer|ceo|chief executive officer|co-?founder(?: & ceo)?)$", re.I)
FORMER = re.compile(r"\b(former|ex-|previously|past|alumni|advisor|investor|board member)\b", re.I)
INBOX_PREFIX = ("security", "compliance", "privacy", "trust", "legal", "dpo")
_hunter_off = {"v": False}


def tier_of(title: str) -> tuple[int, str] | None:
    for t, label, pat in TIERS:
        if title and pat.search(title):
            return t, label
    return None


def works_here(title: str, company: str) -> bool:
    """'Head of Compliance, OtherCo' on Acme's homepage is a customer testimonial, not Acme staff."""
    if FORMER.search(title or ""):
        return False
    m = re.search(r"(?:,|\bat\b|@|\||\s[-\u2013\u2014])\s*([A-Z][\w&.' -]{1,40})\s*$", title or "")
    if not m:
        return True
    other = re.sub(r"[^a-z0-9]", "", m.group(1).lower())
    mine = re.sub(r"[^a-z0-9]", "", company.lower())
    if re.fullmatch(r"(?:emea|apac|americas|global|north america|europe|uk|us|usa|india)", m.group(1).strip(), re.I):
        return True
    if tier_of(m.group(1)) or other in ("cofounder", "founder", "cofounderceo"):
        return True
    return bool(mine) and (other.startswith(mine[:5]) or mine.startswith(other[:5]))


def ascii_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower())


# --------------------------------------------------------------------------- Hunter

def _hunter(path: str, params: dict) -> dict | None:
    if not settings.hunter_api_key or _hunter_off["v"]:
        return None
    key = "hunter:" + path + ":" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    with session() as s:
        row = s.get(ApiCache, key)
        if row:
            return row.value

    def go():
        with httpx.Client(timeout=20, transport=F.TRANSPORT) as c:
            r = c.get(f"https://api.hunter.io/v2/{path}", params={**params, "api_key": settings.hunter_api_key})
        if r.status_code in (401, 403, 429):
            _hunter_off["v"] = True        # credits out / key problem: stop calling Hunter this run
            raise ItemError(f"Hunter HTTP {r.status_code}")
        raise_for(r)
        data = r.json().get("data") or {}
        if data.get("emails") or data.get("email"):    # Hunter charges only when it finds someone
            costs.record("hunter", "hunter")
        return data

    res = call_tool("hunter", go, context={"path": path})
    if res.ok:
        with session() as s:
            s.merge(ApiCache(key=key, value=res.value))
        return res.value
    return None


def reset_hunter() -> None:
    _hunter_off["v"] = False


# --------------------------------------------------------------------------- collect + rank

def collect(company: str, domain: str, ev: dict) -> tuple[list[dict], str | None]:
    people: dict[str, dict] = {}
    pattern = None

    def add(name, title, email=None, status=None, source="", conf=0):
        if not name or not title or not works_here(title, company):
            return
        title = re.sub(rf"\s*(?:,|\bat\b|\bof\b|@|\|)\s*{re.escape(company)}\b.*$", "", title, flags=re.I).strip() or title
        k = ascii_key(name)
        if not k:
            return
        p = people.setdefault(k, {"name": name.strip(), "title": title.strip(), "email": None, "email_status": None,
                                  "sources": [], "confidence": 0})
        p["email"] = p["email"] or email
        p["email_status"] = p["email_status"] or status
        p["confidence"] = max(p["confidence"], conf or 0)
        if source and source not in p["sources"]:
            p["sources"].append(source)

    data = _hunter("domain-search", {"domain": domain, "limit": 10, "type": "personal"})
    if data:
        pattern = data.get("pattern")
        for e in data.get("emails", []):
            nm = " ".join(x for x in (e.get("first_name"), e.get("last_name")) if x)
            add(nm, e.get("position") or "", e.get("value"), (e.get("verification") or {}).get("status"),
                "Hunter", e.get("confidence") or 0)
    for p in ev.get("people", []):
        add(p["name"], p["title"], source="company website")
    if not any((tier_of(p["title"]) or (9,))[0] <= 2 for p in people.values()):
        res = search(f'site:linkedin.com/in "{company}" ("Head of Compliance" OR CISO OR "Head of Security" OR CTO OR CEO OR Founder)') or []
        for r in res[:6]:
            parts = [x.strip() for x in re.split(r"\s[-–|]\s", r["title"])]
            if len(parts) >= 2 and mentions(company, r["title"] + " " + r["snippet"]):
                title = parts[1] if not mentions(company, parts[1]) or len(parts) == 2 else parts[1]
                if FORMER.search(r["snippet"][:60]):
                    continue
                add(parts[0], title, source="LinkedIn (search)")
    ranked = []
    for p in people.values():
        t = tier_of(p["title"])
        if not t:
            continue
        p["tier"], p["tier_label"] = t
        ranked.append(p)
    ranked.sort(key=lambda p: (p["tier"], not EXACT.match(p["title"].strip()), p["email"] is None, -p["confidence"]))
    return ranked, pattern


def guess_email(name: str, pattern: str | None, domain: str) -> str | None:
    parts = [x for x in re.split(r"\s+", ascii_key(name) and name.lower()) if x]
    if not parts:
        return None
    first, last = ascii_key(parts[0]), ascii_key(parts[-1]) if len(parts) > 1 else ""
    pat = pattern or "{first}"
    local = pat.replace("{first}", first).replace("{last}", last).replace("{f}", first[:1]).replace("{l}", last[:1])
    return f"{local}@{domain}" if local else None


def find_contact(company_id: int, company: str, domain: str, ev: dict) -> dict | None:
    ranked, pattern = collect(company, domain, ev)
    chosen = None
    if ranked:
        p = ranked[0]
        email, status, source = p["email"], p["email_status"], ", ".join(p["sources"])
        if not email:
            parts = p["name"].split()
            data = _hunter("email-finder", {"domain": domain, "first_name": parts[0],
                                            "last_name": parts[-1] if len(parts) > 1 else ""})
            if data and data.get("email"):
                email, status = data["email"], (data.get("verification") or {}).get("status") or "found"
                source += ", Hunter finder"
        if not email:
            email, status = guess_email(p["name"], pattern, domain), "pattern guess"
        chosen = {"name": p["name"], "title": p["title"], "email": email, "email_status": status or "unknown",
                  "source": source, "tier": p["tier"], "tier_label": p["tier_label"]}
    else:
        inbox = next((e for e in ev.get("emails", []) if e.split("@")[0] in INBOX_PREFIX and e.endswith(domain)), None)
        if inbox:
            chosen = {"name": None, "title": f"{inbox.split('@')[0].title()} team inbox", "email": inbox,
                      "email_status": "published inbox", "source": "company website", "tier": 5, "tier_label": "Inbox"}
    if not chosen:
        return None
    chosen["first_name"] = (chosen["name"] or "").split()[0] if chosen.get("name") else None
    chosen["brief"] = brief(chosen, ev)
    with session() as s:
        for old in s.query(Contact).filter(Contact.company_id == company_id).all():
            old.primary = False
        c = Contact(company_id=company_id, name=chosen["name"], first_name=chosen["first_name"], title=chosen["title"],
                    email=chosen["email"], email_status=chosen["email_status"], source=chosen["source"],
                    tier=chosen["tier"], brief=chosen["brief"], primary=True)
        s.add(c)
        s.flush()
        chosen["id"] = c.id
    return chosen


ROLE_PRIORITIES = {
    1: ["audit readiness", "time spent collecting evidence", "keeping several frameworks in step"],
    2: ["one view of control status", "answering customer security reviews", "continuous monitoring"],
    3: ["engineering time lost to audits and security questionnaires", "unblocking enterprise deals"],
    4: ["enterprise deals stalled on security reviews", "getting certified without a large team"],
    5: ["routing compliance questions to the right owner"],
}


def brief(c: dict, ev: dict) -> dict:
    recent = []
    if ev.get("stage", {}).get("evidence"):
        recent.append(ev["stage"]["evidence"][0]["text"][:160])
    if ev.get("compliance_hiring", {}).get("roles"):
        recent.append(f"Hiring: {', '.join(ev['compliance_hiring']['roles'][:2])}")
    return {"role": c.get("tier_label"), "priorities": ROLE_PRIORITIES.get(c.get("tier", 5), []),
            "recent": recent[:3]}
