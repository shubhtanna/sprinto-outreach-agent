"""An offline web for tests and evals. The agent's real code runs; only the network is replaced."""
from __future__ import annotations

from urllib.parse import urlparse

import httpx

from app.research import fetch as F
from app.research import search as S


def page(title: str, body: str, links: str = "") -> str:
    return f"<!doctype html><html><head><title>{title}</title></head><body>{body}{links}</body></html>"


def saas(name: str, *, extra: str = "", employees: int | None = 120, footer: str = "", links: str = "") -> str:
    size = f"<p>We are a team of {employees} people.</p>" if employees else ""
    return page(f"{name} | Workflow platform for finance teams", f"""
      <h1>{name} is the workflow platform for finance teams</h1>
      <p>B2B SaaS that connects your team, your business systems and your customers through one API.</p>
      <p>Integrations with the tools you already use. Book a demo to see how companies run approvals.</p>
      {size}{extra}<footer>{footer}</footer>""",
                '<a href="/security">Security</a><a href="/careers">Careers</a><a href="/pricing">Pricing</a>' + links)


CAREERS_GRC = page("Careers", "<h1>Open roles</h1>" + "".join(f"<p>{t}</p>" for t in (
    "GRC Analyst", "Senior Backend Engineer", "Enterprise Account Executive", "Product Designer",
    "Security Engineer", "Customer Success Manager")) + "<p>Join us and help build the product with a great group.</p>")
CAREERS_PLAIN = page("Careers", "<h1>Open roles</h1>" + "".join(f"<p>{t}</p>" for t in (
    "Backend Engineer", "Product Designer", "Data Analyst", "Office Manager", "Marketing Lead")) + "<p>We hire kind people who care about their craft.</p>")
PRICING_ENT = page("Pricing", "<h1>Pricing</h1><p>Starter for small teams.</p><p>Enterprise plan with SSO, SAML and audit logs. "
                   "Contact sales for custom pricing.</p><p>All plans include support and onboarding for your team.</p>")
SECURITY_PLAIN = page("Security", "<h1>Security at our company</h1><p>We encrypt data in transit and at rest, and we run "
                      "regular backups. Reach the team at any time with questions about how we protect data.</p>")


def site(home: str, **paths: str) -> dict:
    return {"/": home, **{"/" + k.replace("_", "/"): v for k, v in paths.items()}}


class FakeWeb:
    """sites: {domain: {path: html | (status, html)}}; feeds: {url substring: xml}; hunter: {domain: data}"""

    def __init__(self, sites: dict, feeds: dict | None = None, hunter: dict | None = None):
        self.sites, self.feeds, self.hunter = sites, feeds or {}, hunter or {}
        self.requests: list[str] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.requests.append(url)
        p = urlparse(url)
        host = (p.hostname or "").removeprefix("www.")
        for k, xml in self.feeds.items():
            if k in url:
                return httpx.Response(200, text=xml, headers={"content-type": "application/rss+xml"})
        if host == "api.hunter.io":
            d = self.hunter.get(req.url.params.get("domain"))
            if isinstance(d, int):
                return httpx.Response(d, json={"errors": [{"details": "limit"}]})
            return httpx.Response(200, json={"data": d or {}})
        s = self.sites.get(host)
        if s is None:
            if host in ("html.duckduckgo.com", "google.serper.dev"):
                return httpx.Response(200, text="<html></html>", headers={"content-type": "text/html"})
            raise httpx.ConnectError("no such host")
        if isinstance(s, Exception):
            raise s
        v = s.get(p.path.rstrip("/") or "/")
        if v is None:
            return httpx.Response(404, text=page("Not found", "Page not found"), headers={"content-type": "text/html"})
        code, html = v if isinstance(v, tuple) else (200, v)
        return httpx.Response(code, text=html, headers={"content-type": "text/html; charset=utf-8"})

    def __enter__(self):
        self.old = F.TRANSPORT
        F.TRANSPORT = httpx.MockTransport(self.handler)
        F._robots.clear()
        S._cache.clear()
        return self

    def __exit__(self, *a):
        F.TRANSPORT = self.old


def rss(*titles: str) -> str:
    items = "".join(f"<item><title>{t}</title><link>https://news.example/{i}</link></item>" for i, t in enumerate(titles))
    return f'<?xml version="1.0"?><rss><channel>{items}</channel></rss>'
