"""Find a company's real website. It must load, be a real company page (not news/social/parked),
contain the company name, and (for searched/guessed URLs) match the news context - so namesakes are skipped."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from app import llm
from app.research import fetch as F
from app.research.search import search

BLOCKED = {"techcrunch.com", "news.google.com", "google.com", "linkedin.com", "twitter.com", "x.com", "facebook.com",
           "instagram.com", "youtube.com", "crunchbase.com", "wikipedia.org", "bloomberg.com", "reuters.com",
           "forbes.com", "businesswire.com", "prnewswire.com", "globenewswire.com", "medium.com", "github.com",
           "g2.com", "pitchbook.com", "tracxn.com", "dealroom.co", "wellfound.com", "angel.co", "glassdoor.com",
           "indeed.com", "yourstory.com", "inc42.com", "entrackr.com", "economictimes.indiatimes.com", "venturebeat.com",
           "siliconangle.com", "finsmes.com", "fintech.global", "axios.com", "cnbc.com", "zoominfo.com", "apollo.io",
           "owler.com", "cbinsights.com", "producthunt.com", "ycombinator.com", "bing.com", "duckduckgo.com"}
STOP = {"the", "and", "for", "with", "from", "raises", "raised", "series", "funding", "round", "million", "startup",
        "company", "platform", "led", "new", "its", "that", "this", "secures", "lands", "investors"}


def _blocked(url: str) -> bool:
    d = F.domain_of(url)
    return any(d == b or d.endswith("." + b) for b in BLOCKED)


def _owns(name: str, link: str) -> bool:
    """The company's name (or its first word) must be in the main part of the domain."""
    host = F.domain_of(link).split(".")
    main = re.sub(r"[^a-z0-9]", "", host[-3] if len(host) > 2 and len(host[-2]) <= 3 else host[-2] if len(host) > 1 else host[0])
    full, first = re.sub(r"[^a-z0-9]", "", name.lower()), re.sub(r"[^a-z0-9]", "", name.lower().split()[0])
    return full[:8] in main or main in full or (len(first) >= 4 and first in main)


def name_matches(name: str, page: F.Page) -> bool:
    hay = (page.title + " " + page.text[:3000]).lower()
    n = name.lower()
    if re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", hay):
        return True
    compact = re.sub(r"[^a-z0-9]", "", n)
    if len(compact) >= 6 and compact in re.sub(r"[^a-z0-9]", "", hay):
        return True
    first = n.split()[0] if n.split() else ""
    return len(first) >= 5 and first in hay


def context_matches(context: str, name: str, page: F.Page) -> bool:
    words = {w for w in re.findall(r"[a-z]{4,}", context.lower()) if w not in STOP and w not in name.lower()}
    if not words:
        return True
    hay = page.text[:6000].lower()
    return any(w in hay for w in words)


def check(url: str, name: str, context: str = "", need_context: bool = False) -> F.Page | None:
    if not url or _blocked(url):
        return None
    norm = F.normalize_url(url)
    if not norm:
        return None
    p = urlparse(norm)
    page = F.fetch(f"https://{p.hostname}", respect_robots=False, timeout=9)
    if not page.ok or _blocked(page.final_url or norm):
        return None
    if not name_matches(name, page):
        return None
    if need_context and not context_matches(context, name, page):
        return None
    return page if same_company(name, context, page) else None


def same_company(name: str, context: str, page: F.Page) -> bool:
    """Two companies often share a name. The model compares what the news says with what the homepage says; it may only
    reject a site, never invent one. Without a model, the keyword match above is all we have."""
    if not context.strip():
        return True
    o = llm.ask_json("same_company", "You check whether a news item and a website are about the same company. Return JSON only.",
                     f"COMPANY: {name}\nNEWS: {llm.wrap_untrusted('NEWS', context[:600])}\nWEBSITE {page.final_url}: "
                     f"{llm.wrap_untrusted('HOMEPAGE', page.title + chr(10) + page.text[:2500])}\n"
                     'Return {"same": true|false, "why": "<max 12 words>"}. false if the business is clearly different (another industry or product). '
                     "true if it fits, or if the news says too little to tell.", temperature=0, cache=True,
                     validate=lambda x: None if isinstance(x, dict) and isinstance(x.get("same"), bool) else "need same", meta={"company": name})
    return True if o is None else o["same"]


def resolve(name: str, *, hint: str | None = None, article_links: list[str] | None = None,
            context: str = "") -> tuple[str | None, F.Page | None, str]:
    """Return (website, homepage, how_found)."""
    if hint:
        pg = check(hint, name, context)
        if pg:
            return f"https://{F.domain_of(pg.final_url or hint)}", pg, "llm_hint"
    for link in article_links or []:
        if _blocked(link):
            continue
        compact = re.sub(r"[^a-z0-9]", "", name.lower())[:6]
        if compact and compact in F.domain_of(link).replace("-", ""):
            pg = check(link, name, context)
            if pg:
                return f"https://{F.domain_of(pg.final_url or link)}", pg, "article_link"
    res = search(f'"{name}" {" ".join(context.split()[:8])} official site') or []
    for r in res[:5]:
        if _blocked(r["link"]) or not _owns(name, r["link"]):
            continue                                   # an article about the company is not its website
        pg = check(r["link"], name, context, need_context=True)
        if pg:
            return f"https://{F.domain_of(pg.final_url or r['link'])}", pg, "search"
    slug = re.sub(r"[^a-z0-9]", "", name.lower())
    for guess in (f"{slug}.com", f"{slug}.ai", f"{slug}.io", f"get{slug}.com", f"{slug}.co"):
        pg = check(guess, name, context, need_context=True)
        if pg:
            return f"https://{F.domain_of(pg.final_url or guess)}", pg, "domain_guess"
    return None, None, "not_found"


def name_from_page(url: str, page: F.Page | None) -> str:
    """For pasted URLs: derive a display name from the title or the domain."""
    if page and page.title:
        t = re.split(r"\s[|\-–—:]\s", page.title)[0].strip()
        if 1 < len(t) <= 40:
            return t
    label = F.domain_of(url).split(".")[0]
    return label.replace("-", " ").title()
