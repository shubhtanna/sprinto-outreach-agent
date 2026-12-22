"""Bounded page fetching + failure detection (class slide: "Scraping fails more often than it works").

A 200 response is not proof of success. Every page is classified:
  ok | blocked (bot wall) | captcha | login_wall | rate_limited | geo_blocked | parked | soft_404 |
  js_only | non_text | not_found | error
Only `ok` pages are ever used as evidence.
"""
from __future__ import annotations

import re
import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings

UA = "Mozilla/5.0 (compatible; SprintoResearchBot/1.0; +https://sprinto.com)"
MAX_BYTES = 3_000_000
TRANSPORT: httpx.BaseTransport | None = None      # tests/evals inject httpx.MockTransport here
_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}


@dataclass
class Page:
    url: str
    final_url: str = ""
    http_status: int = 0
    status: str = "error"           # see module docstring
    note: str = ""
    title: str = ""
    text: str = ""
    html: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)   # (absolute url, anchor text)
    content_type: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8"},
                        follow_redirects=True, max_redirects=5, timeout=settings.fetch_timeout,
                        transport=TRANSPORT)


def normalize_url(raw: str) -> str | None:
    raw = (raw or "").strip().strip(",;")
    if not raw or " " in raw:
        return None
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    p = urlparse(raw)
    host = (p.hostname or "").lower()
    if not host or "." not in host or not re.match(r"^[a-z0-9.-]+$", host):
        return None
    return f"https://{host}{p.path if p.path not in ('', '/') else ''}".rstrip("/")


def domain_of(url: str) -> str:
    host = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def robots_allowed(url: str) -> bool:
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            with client() as c:
                r = c.get(base + "/robots.txt", timeout=8)
            if r.status_code == 200 and len(r.text) < 200_000:
                rp.parse(r.text.splitlines())
                _robots[base] = rp
            else:
                _robots[base] = None
        except Exception:
            _robots[base] = None
    rp = _robots[base]
    return True if rp is None else rp.can_fetch(UA, url)


_BOT = re.compile(r"just a moment\.\.\.|checking your browser|cf-chl|attention required|cf-browser-verification|"
                  r"ddos protection by|access denied.{0,40}akamai|incapsula incident|perimeterx|"
                  r"please enable cookies.{0,60}continue|request unsuccessful\. incapsula", re.I)
_CAPTCHA = re.compile(r"g-recaptcha|hcaptcha|captcha-delivery|are you a robot|verify you are human|"
                      r"cf-turnstile|i'm not a robot", re.I)
_LOGIN = re.compile(r"authwall|sign in to (?:view|continue|see)|log in to (?:view|continue)|"
                    r"please (?:log|sign) in|join linkedin", re.I)
_PARKED = re.compile(r"this domain (?:is|may be) for sale|buy this domain|domain is parked|parked free|"
                     r"godaddy\.com/domainsearch|sedo\.com|dan\.com|hugedomains|afternic|"
                     r"domain has expired|parkingcrew|bodis\.com", re.I)
_SOFT404 = re.compile(r"\b(?:page not found|404 error|error 404|page (?:you|you're) looking for "
                      r"(?:doesn't|does not|can't|cannot) (?:exist|be found)|nothing (?:was )?found here)\b", re.I)
_GEO = re.compile(r"not available in your (?:country|region)|unavailable in your region|geo-?block", re.I)


def html_to_text(html: str) -> tuple[str, str, BeautifulSoup]:
    soup = BeautifulSoup(html, "lxml")
    title = (soup.title.get_text(" ", strip=True) if soup.title else "")[:300]
    for t in soup(["script", "style", "noscript", "svg", "template", "iframe"]):
        t.decompose()
    # hidden text is a prompt-injection vector and not visible evidence
    for t in soup.select('[style*="display:none"], [style*="display: none"], [hidden], [aria-hidden="true"], '
                         '[style*="visibility:hidden"], [style*="visibility: hidden"]'):
        t.decompose()
    text = soup.get_text("\n", strip=True)
    text = re.sub(r"\n{2,}", "\n", text)
    return title, text, soup


def detect(http_status: int, html: str, text: str, final_url: str, content_type: str = "") -> tuple[str, str]:
    low_html = html[:200_000].lower()
    if http_status == 429:
        return "rate_limited", "HTTP 429"
    if http_status == 451:
        return "geo_blocked", "HTTP 451"
    if _BOT.search(low_html) and (http_status in (403, 503) or len(text) < 1500):
        return "blocked", "bot protection page"
    if _CAPTCHA.search(low_html) and len(text) < 3000:
        return "captcha", "captcha challenge"
    if http_status in (401, 403):
        return "blocked", f"HTTP {http_status}"
    if http_status == 404 or http_status == 410:
        return "not_found", f"HTTP {http_status}"
    if http_status >= 400:
        return "error", f"HTTP {http_status}"
    if content_type and not any(k in content_type for k in ("html", "text", "xml")):
        return "non_text", f"content-type {content_type}"
    path = urlparse(final_url).path.lower()
    if re.search(r"/(login|signin|sign-in|auth|authwall|checkpoint)\b", path) or (_LOGIN.search(text[:3000]) and len(text) < 2500):
        return "login_wall", "login required"
    if _PARKED.search(low_html) and len(text) < 4000:
        return "parked", "parked / for-sale domain"
    if _GEO.search(text[:3000]) and len(text) < 2500:
        return "geo_blocked", "geo-blocked"
    if _SOFT404.search(text[:1500]) and len(text) < 2500:
        return "soft_404", "soft 404 (200 with 'not found')"
    if len(text) < 80:
        if re.search(r'<div id="(?:root|app|__next)"|ng-app|data-reactroot|window\.__NUXT__', html, re.I):
            return "js_only", "JavaScript-only page (no server-rendered text)"
        return "js_only" if "<script" in low_html else "error", "almost no visible text"
    return "ok", ""


def _render_js(url: str) -> str | None:
    if not settings.use_playwright:
        return None
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(user_agent=UA)
            pg.goto(url, timeout=settings.fetch_timeout * 1000, wait_until="networkidle")
            pg.mouse.wheel(0, 4000)       # trigger lazy loading
            pg.wait_for_timeout(800)
            html = pg.content()
            b.close()
            return html
    except Exception:
        return None


def fetch(url: str, *, respect_robots: bool = True, render_js: bool = True, timeout: float | None = None) -> Page:
    page = Page(url=url)
    if respect_robots and not robots_allowed(url):
        page.status, page.note = "blocked", "disallowed by robots.txt"
        return page
    timeout = timeout or settings.fetch_timeout
    deadline = time.monotonic() + timeout
    try:
        with client() as c:
            with c.stream("GET", url, timeout=timeout) as r:
                page.http_status = r.status_code
                page.final_url = str(r.url)
                page.content_type = r.headers.get("content-type", "").lower()
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES or time.monotonic() > deadline:
                        page.note = "truncated (size/time cap)"
                        break
                enc = r.encoding or "utf-8"
        try:
            page.html = bytes(buf).decode(enc, errors="replace")
        except LookupError:
            page.html = bytes(buf).decode("utf-8", errors="replace")
    except httpx.TimeoutException:
        page.status, page.note = "error", "timeout"
        return page
    except httpx.TooManyRedirects:
        page.status, page.note = "error", "too many redirects"
        return page
    except Exception as e:  # noqa: BLE001
        page.status, page.note = "error", f"{type(e).__name__}: {str(e)[:120]}"
        return page

    if "html" in page.content_type or page.html.lstrip()[:200].lower().startswith(("<!doctype", "<html")) or "<body" in page.html[:5000].lower():
        page.title, page.text, soup = html_to_text(page.html)
        base = page.final_url or url
        for a in soup.find_all("a", href=True)[:600]:
            href = a["href"].strip()
            if href.startswith(("mailto:", "tel:", "javascript:", "#")):
                if href.startswith("mailto:"):
                    page.links.append((href, a.get_text(" ", strip=True)[:80]))
                continue
            page.links.append((urljoin(base, href), a.get_text(" ", strip=True)[:80]))
    else:
        page.text = page.html if "text" in page.content_type else ""
    status, note = detect(page.http_status, page.html, page.text, page.final_url or url, page.content_type)
    if status == "js_only" and render_js:
        rendered = _render_js(page.final_url or url)
        if rendered:
            page.html = rendered
            page.title, page.text, _ = html_to_text(rendered)
            status, note = detect(200, rendered, page.text, page.final_url or url)
            note = (note + " (rendered with headless browser)").strip()
    page.status, page.note = status, page.note or note
    return page
