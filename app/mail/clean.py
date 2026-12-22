"""Turn a raw reply into only the new words the prospect wrote. Hidden HTML, quoted history, signatures and
attachments never reach the model."""
from __future__ import annotations

import re

from app.mail.provider import Inbound
from app.research.fetch import html_to_text

QUOTE = re.compile(r"^\s*(?:-{2,}\s*(?:original|forwarded) message|_{8,}|-{5,}\s*forwarded)", re.I)
ON_WROTE = re.compile(r"^\s*On\b.{4,200}\bwrote:\s*$", re.I | re.S)
OUTLOOK = re.compile(r"^\s*\*?From:\*?\s.+", re.I)
OUTLOOK_NEXT = re.compile(r"^\s*\*?(?:Sent|Date|To|Subject):\*?\s", re.I)
SIG = re.compile(r"^\s*(?:--\s*|sent from my \w+.*|get outlook for .*)$", re.I)
SIGNOFF = re.compile(r"^\s*(?:thanks|thank you|many thanks|best|best regards|kind regards|warm regards|regards|cheers|sincerely)\s*[,.!]?\s*$", re.I)
ZERO_WIDTH = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")
AUTO_SUBJECT = re.compile(r"^\s*(?:auto(?:matic)?[ -]?reply|out of (?:the )?office|autoreply|away from)\b", re.I)


def unwrap(lines: list[str]) -> list[str]:
    """Mail programs break long lines at about 72 characters. Put sentences back together, so nothing is judged by half."""
    out: list[str] = []
    for ln in lines:
        prev = out[-1] if out else ""
        if ln.strip() and len(prev.rstrip()) >= 50 and not re.match(r"\s*(?:[-*\u2022]|\d+[.)])\s", ln):
            out[-1] = prev.rstrip() + " " + ln.strip()
        else:
            out.append(ln)
    return out


def clean_body(m: Inbound) -> str:
    body = m.text if m.text.strip() else html_to_text(m.html)[1] if m.html else ""
    lines = ZERO_WIDTH.sub("", body.replace("\r\n", "\n").replace("\r", "\n")).split("\n")
    kept: list[str] = []
    for i, line in enumerate(lines):
        if QUOTE.match(line) or SIG.match(line):
            break
        if re.match(r"^\s*On\s", line) and any(ON_WROTE.match(" ".join(lines[i:i + k])) for k in (1, 2, 3)):
            break
        if OUTLOOK.match(line) and any(OUTLOOK_NEXT.match(x) for x in lines[i + 1:i + 5]):
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    for i in range(len(kept) - 1, 0, -1):
        if SIGNOFF.match(kept[i]) and any(x.strip() for x in kept[:i]):
            if len([x for x in kept[i + 1:] if x.strip()]) <= 6:
                kept = kept[:i]
            break
    return re.sub(r"\n{3,}", "\n\n", "\n".join(unwrap(kept))).strip()[:8000]


def is_auto(m: Inbound) -> bool:
    h = m.headers
    return (h.get("auto-submitted", "no").lower() not in ("no", "") or "x-autoreply" in h or "x-autorespond" in h
            or h.get("precedence", "").lower() in ("bulk", "auto_reply", "junk") or bool(AUTO_SUBJECT.match(m.subject)))


def is_bounce(m: Inbound) -> bool:
    return bool(re.match(r"(mailer-daemon|postmaster)@", m.from_addr))
