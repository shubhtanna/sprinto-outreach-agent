"""Code checks on every drafted message (first emails AND agent replies). The model proposes, code decides.
A failing message is never sent: it is retried once with the errors, then replaced by a safe template."""
from __future__ import annotations

import re
from functools import lru_cache

from app.config import ROOT

STOP = set("""a an the and or but if of to in on at for with from by as is are was were be been it its this that these
those you your we our us i me my they them their he she his her not no so do does did can could would should will
just very more most much many some any each every about into over under than then there here what when where which
who why how also all both only own same such too new now one two get got make made help helps saw see noticed
team teams company companies business platform work working""".split())


@lru_cache
def forbidden() -> tuple[list[str], list[re.Pattern]]:
    words, pats = [], []
    for line in (ROOT / "knowledge" / "forbidden_phrases.txt").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("re:"):
            pats.append(re.compile(line[3:], re.I))
        else:
            words.append(line.lower())
    return words, pats


@lru_cache
def allowed_terms() -> str:
    return (ROOT / "knowledge" / "allowed_terms.txt").read_text()


@lru_cache
def facts_text() -> str:
    return (ROOT / "knowledge" / "sprinto.md").read_text()


def forbidden_hits(text: str) -> list[str]:
    low = text.lower()
    words, pats = forbidden()
    hits = [w for w in words if w in low]
    hits += [p.pattern for p in pats if p.search(text)]
    return hits


NUM = re.compile(r"(?<![\w.])(?:[$€£₹]\s?)?\d[\d,]*(?:\.\d+)?\s?(?:%|\+|[kmb]\b|million|billion|crore)?", re.I)


def numbers(text: str) -> list[str]:
    return [m.group(0).strip() for m in NUM.finditer(text)]


def _num_core(n: str) -> str:
    return re.sub(r"[^\d.]", "", n)


def unsupported_numbers(text: str, corpus: str) -> list[str]:
    """Every number must appear in the evidence / approved facts / thread. Times in a code-rendered slot block
    are removed before calling this."""
    pool = {_num_core(n) for n in numbers(corpus + "\n" + allowed_terms() + "\n" + facts_text())}
    bad = []
    for n in numbers(text):
        core = _num_core(n)
        if core and core not in pool:
            bad.append(n)
    return bad


def content_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2]


def claim_supported(claim: str, quote: str, topic: str = "") -> bool:
    words = content_words(claim)
    if not words:
        return True
    pool = set(content_words(quote)) | set(content_words(topic))
    covered = [w for w in words if w in pool or any(w[:5] == p[:5] for p in pool if len(w) >= 5 and len(p) >= 5)]
    return len(covered) / len(words) >= 0.6


TIME = re.compile(r"\b(?:[01]?\d|2[0-3])(?::[0-5]\d)\s?(?:am|pm)?\b|\b(?:1[0-2]|0?[1-9])\s?(?:am|pm)\b|"
                  r"\b(?:mon|tue|wed|thu|fri|sat|sun)(?:day|sday|nesday|rsday|urday)?\b|"
                  r"\b\d{1,2}(?:st|nd|rd|th)?\s(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|"
                  r"\b(?:tomorrow|tonight|next week|later today|today at)\b|\b(?:call|talk|meet|chat|speak)\w* today\b", re.I)


def stray_times(model_text: str) -> list[str]:
    """The model must never type a time or date; times are rendered by code from structured slot data."""
    return [m.group(0) for m in TIME.finditer(model_text)]


PLACEHOLDER = re.compile(r"\[[A-Za-z][^\]\n]{1,40}\]|\{\{?[^}\n]{1,40}\}|<[A-Za-z][A-Za-z _]{1,30}>|\bXX+\b|\bTBD\b")


def question_count(text: str) -> int:
    return text.count("?")


def word_count(text: str) -> int:
    return len(re.findall(r"\b\w+\b", text))


def other_names(text: str, names: list[str]) -> list[str]:
    low = text.lower()
    return [n for n in names if n and len(n) > 2 and re.search(r"(?<![a-z0-9])" + re.escape(n.lower()) + r"(?![a-z0-9])", low)]


URL = re.compile(r"https?://[^\s)>\]]+", re.I)
LINK_ALLOW = ("sprinto.com", "meet.google.com")


def bad_links(text: str, extra_allowed: tuple[str, ...] = ()) -> list[str]:
    return [u for u in URL.findall(text) if not any(d in u for d in LINK_ALLOW + extra_allowed)]


def check_message(text: str, *, corpus: str, max_words: int, max_questions: int = 2, min_words: int = 15,
                  other_companies: list[str] | None = None, allow_times: bool = False,
                  extra_links: tuple[str, ...] = ()) -> list[str]:
    problems = []
    if word_count(text) > max_words:
        problems.append(f"too long ({word_count(text)} words > {max_words})")
    if word_count(text) < min_words:
        problems.append("too short")
    ph = PLACEHOLDER.search(text)
    if ph:
        problems.append(f"placeholder left in: {ph.group(0)}")
    hits = forbidden_hits(text)
    if hits:
        problems.append(f"forbidden phrases: {', '.join(hits[:4])}")
    if question_count(text) > max_questions:
        problems.append(f"more than {max_questions} questions (one ask only)")
    nums = unsupported_numbers(text, corpus)
    if nums:
        problems.append(f"numbers not in evidence/facts: {', '.join(nums[:4])}")
    if not allow_times:
        st = stray_times(text)
        if st:
            problems.append(f"model wrote a time/date: {', '.join(st[:3])}")
    leaks = other_names(text, other_companies or [])
    if leaks:
        problems.append(f"mentions another prospect: {', '.join(leaks)}")
    links = bad_links(text, extra_links)
    if links:
        problems.append(f"link not allowed: {links[0]}")
    caps = [w for w in re.findall(r"\b[A-Z]{5,}\b", text) if w not in ("HIPAA", "SCIM", "SAML", "FEDRAMP")]
    if caps:
        problems.append(f"all-caps shouting: {caps[0]}")
    return problems
