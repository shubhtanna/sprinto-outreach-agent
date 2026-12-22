"""Mail providers: Gmail (real) and an in-memory fake (tests, evals, the local simulator).

`send` has no recipient parameter on purpose: every email goes to constants.RECIPIENT."""
from __future__ import annotations

import base64
import html as _html
import itertools
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parseaddr

import httpx

from app.config import settings
from app.constants import RECIPIENT
from app.mail import google_auth as G
from app.timeutil import utcnow
from app.tools import UnknownResult, raise_for

API = "https://gmail.googleapis.com/gmail/v1/users/me"


@dataclass
class Inbound:
    provider_id: str
    thread_id: str | None
    from_addr: str
    subject: str
    text: str = ""
    html: str = ""
    rfc_id: str | None = None
    refs: list[str] = field(default_factory=list)
    headers: dict = field(default_factory=dict)
    at: datetime | None = None


@dataclass
class Sent:
    provider_id: str
    thread_id: str
    rfc_id: str | None


def as_html(text: str) -> str:
    """The same words, as a normal-looking email: no logo, no tracking, no styling beyond what a person's email has."""
    paras = []
    for p in re.split(r"\n\s*\n", text.strip()):
        t = _html.escape(p.strip()).replace("\n", "<br>")
        t = re.sub(r"(https://[^\s<]+)", r'<a href="\1">\1</a>', t)
        paras.append(f"<p>{t}</p>")
    return '<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5">' + "".join(paras) + "</div>"


class GmailProvider:
    name = "gmail"

    def ready(self) -> str | None:
        return None if G.configured() else "Google is not connected"

    def send(self, subject: str, body: str, *, thread_id: str | None = None, in_reply_to: str | None = None) -> Sent:
        m = EmailMessage()
        m["To"] = RECIPIENT
        if settings.sender_email:
            m["From"] = f"{settings.sender_name} <{settings.sender_email}>"
        m["Subject"] = subject
        if in_reply_to:
            m["In-Reply-To"] = in_reply_to
            m["References"] = in_reply_to
        m.set_content(body)
        m.add_alternative(as_html(body), subtype="html")      # plain text alone arrives with lines broken mid-sentence
        payload = {"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()}
        if thread_id:
            payload["threadId"] = thread_id
        try:
            r = G.request("POST", f"{API}/messages/send", json=payload)
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError) as e:
            found = self.find_sent(subject, body)          # it may have gone out: look before doing anything else
            if found:
                return found
            raise UnknownResult(f"send timed out ({type(e).__name__})")
        raise_for(r)
        d = r.json()
        return Sent(d["id"], d["threadId"], self._rfc_id(d["id"]))

    def _rfc_id(self, mid: str) -> str | None:
        try:
            r = G.request("GET", f"{API}/messages/{mid}", params={"format": "metadata", "metadataHeaders": "Message-ID"})
            for h in r.json().get("payload", {}).get("headers", []):
                if h["name"].lower() == "message-id":
                    return h["value"]
        except Exception:
            pass
        return None

    def find_sent(self, subject: str, body: str) -> Sent | None:
        """Is this exact email already in Sent? Used after a crash or timeout, so nothing goes out twice."""
        q = f'in:sent to:{RECIPIENT} subject:"{subject.replace(chr(34), "")}" newer_than:1d'
        r = G.request("GET", f"{API}/messages", params={"q": q, "maxResults": 10})
        raise_for(r)
        want = re.sub(r"\s+", "", body)
        for m in r.json().get("messages", []):
            full = self.get(m["id"])
            if re.sub(r"\s+", "", full.text) == want:
                return Sent(full.provider_id, full.thread_id or "", full.rfc_id)
        return None

    def get(self, mid: str) -> Inbound:
        r = G.request("GET", f"{API}/messages/{mid}", params={"format": "full"})
        raise_for(r)
        return parse_gmail(r.json())

    def poll(self, known: set[str], thread_ids: list[str], deep: bool = False, since: datetime | None = None) -> list[Inbound]:
        """New inbound mail for us. The quick check reads only mail from the prospect inbox's domain (one cheap list
        call); the deep check also looks inside our own threads, for bounces and replies from other addresses.
        No other mail in the account is ever opened."""
        ids: list[str] = []
        domain = RECIPIENT.split("@")[1]
        who = RECIPIENT if domain in ("gmail.com", "outlook.com", "yahoo.com") else domain
        q = f"from:{who} in:anywhere " + (f"after:{int(since.timestamp()) - 60}" if since else "newer_than:2d")
        r = G.request("GET", f"{API}/messages", params={"q": q, "maxResults": 50})
        raise_for(r)
        ids += [m["id"] for m in r.json().get("messages", [])]
        if deep:
            for t in thread_ids:
                tr = G.request("GET", f"{API}/threads/{t}", params={"format": "minimal"})
                if tr.status_code == 200:
                    ids += [m["id"] for m in tr.json().get("messages", []) if "SENT" not in m.get("labelIds", [])]
        out = [self.get(i) for i in dict.fromkeys(ids) if i not in known]
        me = (settings.sender_email or "").lower()
        return sorted((m for m in out if not me or m.from_addr != me), key=lambda m: m.at or utcnow())


def _walk(part: dict, out: dict) -> None:
    mime = part.get("mimeType", "")
    data = (part.get("body") or {}).get("data")
    if data and not part.get("filename"):            # attachments are never read
        txt = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")
        if mime == "text/plain":
            out["text"] = out.get("text", "") + txt
        elif mime == "text/html":
            out["html"] = out.get("html", "") + txt
    for p in part.get("parts") or []:
        _walk(p, out)


def parse_gmail(m: dict) -> Inbound:
    pl = m.get("payload") or {}
    h = {x["name"].lower(): x["value"] for x in pl.get("headers", [])}
    parts: dict = {}
    _walk(pl, parts)
    refs = re.findall(r"<[^<>\s]+>", (h.get("references", "") + " " + h.get("in-reply-to", "")))
    return Inbound(provider_id=m["id"], thread_id=m.get("threadId"), from_addr=parseaddr(h.get("from", ""))[1].lower(),
                   subject=h.get("subject", ""), text=parts.get("text", "")[:50000], html=parts.get("html", "")[:200000],
                   rfc_id=h.get("message-id"), refs=list(dict.fromkeys(refs)),
                   headers={k: h[k] for k in ("auto-submitted", "precedence", "x-autoreply", "x-autorespond", "list-id") if k in h},
                   at=datetime.fromtimestamp(int(m.get("internalDate", 0)) / 1000, timezone.utc))


_ids = itertools.count(1)


class FakeProvider:
    """In-memory mailbox. Evals read `.sent` and inject replies with `.receive`."""
    name = "fake"

    def __init__(self):
        self.sent: list[dict] = []
        self.inbox: list[Inbound] = []
        self.lock = threading.Lock()

    def ready(self) -> str | None:
        return None

    def send(self, subject: str, body: str, *, thread_id: str | None = None, in_reply_to: str | None = None) -> Sent:
        with self.lock:
            n = next(_ids)
            s = Sent(f"m{n}", thread_id or f"g{n}", f"<out{n}@fake>")
            self.sent.append({"to": RECIPIENT, "subject": subject, "body": body, "thread_id": s.thread_id,
                              "id": s.provider_id, "rfc_id": s.rfc_id, "in_reply_to": in_reply_to})
            return s

    def find_sent(self, subject: str, body: str) -> Sent | None:
        for m in self.sent:
            if m["subject"] == subject and m["body"] == body:
                return Sent(m["id"], m["thread_id"], m["rfc_id"])
        return None

    def receive(self, text: str, thread_id: str | None = None, *, subject: str = "Re:", from_addr: str = RECIPIENT,
                headers: dict | None = None, html: str = "", refs: list[str] | None = None, mid: str | None = None) -> Inbound:
        with self.lock:
            n = next(_ids)
            m = Inbound(mid or f"in{n}", thread_id, from_addr, subject, text, html, f"<in{n}@fake>", refs or [],
                        headers or {}, utcnow())
            self.inbox.append(m)
            return m

    def poll(self, known: set[str], thread_ids: list[str], deep: bool = False, since: datetime | None = None) -> list[Inbound]:
        return [m for m in self.inbox if m.provider_id not in known]


_provider = None


def provider():
    global _provider
    if _provider is None:
        _provider = FakeProvider() if settings.email_provider == "fake" else GmailProvider()
    return _provider


def set_provider(p) -> None:
    global _provider
    _provider = p


__all__ = ["Inbound", "Sent", "provider", "set_provider", "FakeProvider", "GmailProvider"]
