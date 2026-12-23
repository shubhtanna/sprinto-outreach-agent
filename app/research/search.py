"""Web search (Serper if a key is set, else DuckDuckGo HTML). Returns [] for no results, None if unavailable."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from app import costs
from app.config import settings
from app.research import fetch as F

_cache: dict[str, list | None] = {}
STATS = {"queries": 0}
_ddg = {"fails": 0}             # the free fallback often blocks servers: after 3 failures in a row, stop waiting for it


def real_link(url: str) -> str:
    """Some results carry a temporary google.com/goto link. Follow it one step to the page itself; "" if it doesn't lead anywhere."""
    if not re.match(r"https?://(?:www\.)?google\.[a-z.]+/(?:goto|url)\b", url):
        return url
    try:
        with httpx.Client(timeout=6, transport=F.TRANSPORT, headers={"User-Agent": F.UA}, follow_redirects=False) as c:
            r = c.get(url)
        to = r.headers.get("location") or (re.search(r"""(?:url=|href=|replace\()["']?(https?://(?!(?:www\.)?google\.)[^"'>\s)]+)""", r.text) or [None, ""])[1]
        return to if to.startswith("http") and not re.match(r"https?://[^/]*google\.", to) else ""
    except Exception:  # noqa: BLE001
        return ""


def search(query: str, n: int = 6) -> list[dict] | None:
    if query in _cache:
        return _cache[query]
    out: list[dict] | None = None
    STATS["queries"] += 1
    if settings.serper_api_key:
        try:
            with httpx.Client(timeout=15, transport=F.TRANSPORT) as c:
                r = c.post("https://google.serper.dev/search",
                           headers={"X-API-KEY": settings.serper_api_key},
                           json={"q": query, "num": n})
            if r.status_code == 200:
                costs.record("serper", "serper")
                out = [{"title": x.get("title", ""), "link": real_link(x.get("link", "")), "snippet": x.get("snippet", ""), "date": x.get("date", "")}
                       for x in r.json().get("organic", [])[:n]]
                out = [x for x in out if x["link"]]          # nothing can be cited without a page behind it
        except Exception:
            out = None
    if out is None and _ddg["fails"] < 3:
        try:
            with httpx.Client(timeout=8, headers={"User-Agent": F.UA}, transport=F.TRANSPORT,
                              follow_redirects=True) as c:
                r = c.post("https://html.duckduckgo.com/html/", data={"q": query})
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "lxml")
                out = []
                for res in soup.select(".result")[:n]:
                    a = res.select_one("a.result__a")
                    if not a:
                        continue
                    href = a.get("href", "")
                    if "uddg=" in href:
                        href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
                    sn = res.select_one(".result__snippet")
                    out.append({"title": a.get_text(" ", strip=True), "link": href,
                                "snippet": sn.get_text(" ", strip=True) if sn else ""})
        except Exception:
            out = None
        _ddg["fails"] = 0 if out else _ddg["fails"] + 1
    _cache[query] = out
    return out


def mentions(name: str, text: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(name.lower()) + r"(?![a-z0-9])", (text or "").lower()))
