"""Stage 1: pull company / round / B2B from headlines (LLM, with a rule fallback), then filter in code."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app import llm
from app.constants import COMPETITORS, REASON_STAGE
from app.discovery.sources import NewsItem

STAGE1_SYSTEM = ("You screen startup funding news for Sprinto, which sells compliance automation "
                 "(SOC 2, ISO 27001, GDPR, HIPAA) to B2B SaaS companies. Return JSON only.")
STAGE1_PROMPT = """For each numbered headline, identify the company that RAISED money (never the investor).
Return {{"results": [{{"i": <number>, "company": "<name only, no descriptors>",
 "stage": "Seed"|"Series A"|"Series B"|"Series C"|"Series D+"|"Other"|null,
 "amount": "<e.g. $25M or null>", "b2b_software": true|false|null,
 "website": "<official website only if certain, else null>", "one_liner": "<what they sell, max 15 words>"}}]}}
Skip headlines that are not about one specific company raising a round. Never guess a stage that is not stated.

{headlines}"""

_VERBS = r"(?:has raised|raises?|raised|lands|secures?|bags|closes|nabs|snags|gets|announces|completes)"
_DESCRIPTORS = re.compile(r"^(?:[A-Z][\w-]*\s)?(?:AI|SaaS|fintech|healthtech|insurtech|HR|B2B|cybersecurity|security|"
                          r"data|cloud|startup|platform|company|unicorn)[\w\s-]*?\s(?=[A-Z])", re.I)
B2B_WORDS = re.compile(r"\b(saas|b2b|enterprise|platform|api|software|infrastructure|devops|security|compliance|"
                       r"analytics|workflow|automation|payroll|hr tech|fintech|crm|developer|cloud|data)\b", re.I)
CONSUMER_WORDS = re.compile(r"\b(consumer|d2c|dtc|snack|beverage|fashion|apparel|restaurant|dating|game|gaming|"
                            r"fitness app|grocery|food delivery|cosmetics|beauty|e-?commerce brand)\b", re.I)


def stage_from_text(text: str) -> str | None:
    t = text.lower()
    m = re.search(r"series ([a-h])\b", t)
    if m:
        letter = m.group(1).upper()
        return f"Series {letter}" if letter in "ABC" else "Series D+"
    if re.search(r"\bpre-?seed\b|\bseed\b", t):
        return "Seed"
    if re.search(r"\bipo\b|\bpublicly listed\b|\bnasdaq\b|\bnyse\b", t):
        return "Other"
    return None


def amount_from_text(text: str) -> str | None:
    m = re.search(r"([$€£₹]\s?\d[\d.,]*\s?(?:[mbk]|million|billion|crore|cr)?)", text, re.I)
    return m.group(1).replace(" ", "") if m else None


def company_from_headline(title: str) -> str | None:
    title = re.sub(r"[()]", " ", title.replace("\u2019", "'").replace("\u2018", "'"))
    t = re.sub(r"^(?:exclusive|breaking|scoop)\s*[:|-]\s*", "", title.strip(), flags=re.I)
    m = re.match(rf"(.+?)\s+{_VERBS}\b", t, re.I)
    if not m:
        return None
    name = m.group(1).split(",")[0].strip()
    name = re.sub(r"^.*?'s\s+", "", name)
    name = _DESCRIPTORS.sub("", name).strip()
    words = name.split()
    caps = []
    for w in reversed(words):
        if w[:1].isupper() or w[:1].isdigit():
            caps.insert(0, w)
        else:
            break
    name = " ".join(caps) or name
    name = name.strip(" \"'()[]{}.:;,-")
    if len(name) < 3 or name.lower() in ("the", "this", "startup", "company", "here", "how", "why") or re.search(r"\b(?:hits|says|valuation|after|with)\b", name):
        return None
    return name[:80]


def norm_name(name: str) -> str:
    n = name.lower()
    n = re.sub(r"\b(inc|ltd|llc|corp|corporation|technologies|technology|labs|ai|hq|co|io|pvt|private|limited)\b", " ", n)
    return re.sub(r"[^a-z0-9]", "", n)


@dataclass
class Candidate:
    company: str
    stage: str | None
    amount: str | None
    b2b: bool | None
    website: str | None
    one_liner: str | None
    item: NewsItem
    skip_reason: str | None = None


def _rule_extract(it: NewsItem) -> Candidate | None:
    name = company_from_headline(it.title)
    if not name:
        return None
    text = f"{it.title} {it.summary}"
    b2b = None
    if CONSUMER_WORDS.search(text) and not B2B_WORDS.search(text):
        b2b = False
    elif len(B2B_WORDS.findall(text)) >= 1:
        b2b = True
    return Candidate(name, stage_from_text(text), amount_from_text(text), b2b, None, None, it)


def extract(items: list[NewsItem]) -> list[Candidate]:
    out: list[Candidate] = []
    for start in range(0, len(items), 25):
        chunk = items[start:start + 25]
        lines = "\n".join(f"{i}. {it.title} || {it.summary[:160]}" for i, it in enumerate(chunk))
        res = llm.ask_json("stage1", STAGE1_SYSTEM, STAGE1_PROMPT.format(headlines=llm.wrap_untrusted("HEADLINES", lines)),
                           temperature=0, cache=True,
                           validate=lambda o: None if isinstance(o, dict) and isinstance(o.get("results"), list) else "need {results: [...]}")
        if res:
            for r in res["results"]:
                try:
                    it = chunk[int(r.get("i"))]
                except (TypeError, ValueError, IndexError):
                    continue
                name = (r.get("company") or "").strip()
                if not name:
                    continue
                stage = r.get("stage") or stage_from_text(f"{it.title} {it.summary}")
                out.append(Candidate(name, stage, r.get("amount") or amount_from_text(it.title), r.get("b2b_software"),
                                     r.get("website"), r.get("one_liner"), it))
        else:
            out.extend(c for c in (_rule_extract(it) for it in chunk) if c)
    return out


def is_competitor(name: str, text: str = "") -> bool:
    n = name.lower()
    return any(c == n or n.startswith(c + " ") for c in COMPETITORS)


def stage1_filter(cands: list[Candidate], seen_norm: set[str]) -> tuple[list[Candidate], list[Candidate]]:
    """Returns (passed, rejected); every rejected one carries skip_reason."""
    passed, rejected, today = [], [], set()
    for c in cands:
        n = norm_name(c.company)
        if not n:
            c.skip_reason = "no company name"
        elif n in today:
            c.skip_reason = "duplicate today"
        elif n in seen_norm:
            c.skip_reason = "seen on an earlier run"
        elif is_competitor(c.company):
            c.skip_reason = "competitor"
        elif c.stage not in ("Series A", "Series B", "Series C"):
            c.skip_reason = REASON_STAGE + (f" ({c.stage})" if c.stage else " (not stated)")
        elif c.b2b is False:
            c.skip_reason = "not B2B SaaS"
        if c.skip_reason:
            rejected.append(c)
        else:
            today.add(n)
            passed.append(c)
    passed.sort(key=lambda c: (c.b2b is not True,))
    return passed, rejected
