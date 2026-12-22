"""Step 1 inputs: funding news from RSS (TechCrunch + Google News). Dealroom needs a paid key (hook only)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from app.config import settings
from app.research import fetch as F
from app.timeutil import as_utc, utcnow

TECHCRUNCH = [f"https://techcrunch.com/category/{c}/feed/" for c in ("venture", "enterprise", "startups", "security")]
GOOGLE_QUERIES = [
    '"Series A" SaaS raises', '"Series B" SaaS raises', '"Series C" SaaS raises',
    '"Series A" B2B software funding', '"Series B" B2B startup funding', '"Series A" startup raises India SaaS',
    '"Series A" fintech raises', '"Series B" healthtech SaaS raises',
]
FUNDING = re.compile(r"\braise[sd]?\b|\bfunding\b|\bseries [a-h]\b|\bsecures?\b|\blands\b|\bbags\b|\bcloses\b|"
                     r"\bnabs\b|\bsnags\b|\binvestment\b|\bround\b", re.I)


@dataclass
class NewsItem:
    title: str
    url: str
    source: str
    published: object | None
    summary: str = ""


def _google_url(q: str, days: int) -> str:
    return (f"https://news.google.com/rss/search?q={quote_plus(q + f' when:{days}d')}"
            f"&hl=en-US&gl=US&ceid=US:en")


def parse_feed(xml: str, source: str) -> list[NewsItem]:
    soup = BeautifulSoup(xml, "xml")
    out = []
    for it in soup.find_all("item"):
        title = (it.title.get_text(strip=True) if it.title else "")
        link = (it.link.get_text(strip=True) if it.link else "")
        pub = None
        if it.pubDate:
            try:
                pub = as_utc(parsedate_to_datetime(it.pubDate.get_text(strip=True)))
            except Exception:
                pub = None
        desc = BeautifulSoup(it.description.get_text() if it.description else "", "lxml").get_text(" ", strip=True)
        src = source
        if source == "Google News" and " - " in title:
            title, pub_name = title.rsplit(" - ", 1)
            src = f"Google News · {pub_name}"
        out.append(NewsItem(title=title.strip(), url=link, source=src, published=pub, summary=desc[:400]))
    return out


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", t.lower())[:80]


def collect(log=lambda m: None) -> list[NewsItem]:
    days = settings.news_lookback_days
    feeds = [(u, "TechCrunch") for u in TECHCRUNCH] + [(_google_url(q, days), "Google News") for q in GOOGLE_QUERIES]
    items: list[NewsItem] = []
    with F.client() as c:
        for url, src in feeds:
            try:
                r = c.get(url, timeout=15)
                if r.status_code == 200:
                    got = parse_feed(r.text, src)
                    items.extend(got)
                    log(f"{src}: {len(got)} items")
                else:
                    log(f"{src}: HTTP {r.status_code}")
            except Exception as e:  # noqa: BLE001
                log(f"{src}: {type(e).__name__}")
    cutoff = utcnow() - timedelta(days=days)
    seen, out = set(), []
    for it in items:
        k = norm_title(it.title)
        if not k or k in seen or not FUNDING.search(it.title):
            continue
        if it.published and it.published < cutoff:
            continue
        seen.add(k)
        out.append(it)
    out.sort(key=lambda i: i.published or cutoff, reverse=True)
    return out
