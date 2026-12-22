"""Tool failure policy (class slide "Four tools, four failure modes").

Every external tool call goes through `call_tool`, which classifies errors and reacts:

  transient   timeout, connection error, 5xx, 429      -> retry (with back-off), then the tool's final action
  permanent   401/403, revoked/invalid_grant, 404       -> abort at once, ZERO retries
  item        a bad input for this one item (bad address, 400/422)  -> retry once, then skip this item

Per-tool final action when retries run out:
  check_calendar -> escalate            (retry occurs before escalation)
  send_email     -> skip               (status "skipped", the pipeline continues)
  book_meeting   -> abort on permanent (status "aborted", 0 retries logged)
  update_crm     -> escalate at once when it fails after a booking (handled by the caller: post_commit)

Every attempt is logged in tool_calls so evals and the Live page can show it.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from app.db import ToolCall, session
from app.events import emit, escalate

# --------------------------------------------------------------------------- errors


class ToolError(Exception):
    def __init__(self, message: str, *, kind: str = "transient", status_code: int | None = None):
        super().__init__(redact(message))
        self.kind = kind
        self.status_code = status_code


class PermanentError(ToolError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message, kind="permanent", status_code=status_code)


class TransientError(ToolError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message, kind="transient", status_code=status_code)


class ItemError(ToolError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message, kind="item", status_code=status_code)


class UnknownResult(ToolError):
    """The call may or may not have happened (e.g. a send that timed out). Never retried blindly."""
    def __init__(self, message: str):
        super().__init__(message, kind="unknown")


# Fault injection for evals: {"check_calendar": [TimeoutError(), None, ...]}; one entry is consumed per attempt.
FAULTS: dict[str, list[BaseException | None]] = {}


def _maybe_fault(tool: str) -> None:
    q = FAULTS.get(tool)
    if q:
        exc = q.pop(0)
        if exc is not None:
            raise exc


_SECRET = re.compile(r"(key=|token=|Bearer\s+|refresh_token\"?:\s*\"?|client_secret=)[A-Za-z0-9._\-/+=]+", re.I)


def redact(text: str) -> str:
    return _SECRET.sub(r"\1***", str(text or ""))[:500]


def classify(exc: BaseException) -> str:
    if isinstance(exc, ToolError):
        return exc.kind
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError,
                        TimeoutError, ConnectionError)):
        return "transient"
    if isinstance(exc, httpx.HTTPStatusError):
        return classify_status(exc.response.status_code, exc.response.text)
    return "transient"


QUOTA = re.compile(r"quota exceeded|ratelimitexceeded|rate limit|user-rate|too many (?:requests|concurrent)|resource_exhausted", re.I)


def classify_status(code: int, body: str = "") -> str:
    b = (body or "").lower()
    if code in (403, 429) and QUOTA.search(b) and "daily" not in b:
        return "transient"                             # Google says "slow down" with a 403: wait, don't give up
    if code in (401, 403) or "invalid_grant" in b or "revoked" in b or "insufficient" in b:
        return "permanent"
    if code == 404:
        return "permanent"
    if code == 429 or code >= 500:
        return "transient"
    if 400 <= code < 500:
        return "item"
    return "transient"


def raise_for(resp: httpx.Response) -> httpx.Response:
    if resp.status_code < 400:
        return resp
    kind = classify_status(resp.status_code, resp.text)
    msg = f"HTTP {resp.status_code}: {resp.text[:200]}"
    raise {"permanent": PermanentError, "item": ItemError}.get(kind, TransientError)(msg, resp.status_code)


# --------------------------------------------------------------------------- policy

@dataclass
class Policy:
    retries_transient: int = 2          # extra attempts after the first
    retries_item: int = 1
    on_exhausted: str = "raise"         # raise | skip | escalate
    backoff_s: float = 0.5


POLICIES: dict[str, Policy] = {
    "check_calendar": Policy(retries_transient=2, on_exhausted="escalate"),
    "send_email": Policy(retries_transient=2, retries_item=1, on_exhausted="skip"),
    "book_meeting": Policy(retries_transient=2, on_exhausted="escalate"),
    "update_crm": Policy(retries_transient=1, on_exhausted="escalate"),
    "hunter": Policy(retries_transient=1, retries_item=0, on_exhausted="skip"),
    "fetch_page": Policy(retries_transient=1, on_exhausted="skip"),
    "llm": Policy(retries_transient=1, on_exhausted="raise"),
    "read_inbox": Policy(retries_transient=1, on_exhausted="raise"),
}

SLEEP: Callable[[float], None] = time.sleep   # tests replace this


@dataclass
class ToolResult:
    ok: bool
    status: str                     # ok | skipped | aborted | escalated | failed
    value: Any = None
    attempts: int = 0
    retries: int = 0
    error: str | None = None
    error_type: str | None = None
    escalation_id: int | None = None
    log: list = field(default_factory=list)


def _log(tool: str, attempt: int, status: str, err_type: str | None, err: str | None, ctx: dict) -> None:
    try:
        with session() as s:
            s.add(ToolCall(tool=tool, attempt=attempt, status=status, error_type=err_type,
                           error=redact(err) if err else None, context=ctx))
    except Exception:
        pass


def call_tool(tool: str, fn: Callable[[], Any], *, context: dict | None = None,
              thread_id: str | None = None, company_id: int | None = None,
              post_commit: bool = False) -> ToolResult:
    """post_commit: this call follows a step that cannot be undone (a booked meeting). A failure escalates to a
    human at once, in the same cycle, with no retry first."""
    pol = POLICIES.get(tool, Policy())
    ctx = dict(context or {})
    attempt = 0
    while True:
        attempt += 1
        try:
            _maybe_fault(tool)
            val = fn()
            _log(tool, attempt, "ok", None, None, ctx)
            return ToolResult(True, "ok", val, attempt, attempt - 1)
        except Exception as exc:  # noqa: BLE001
            kind = classify(exc)
            msg = redact(str(exc))
            if post_commit:
                _log(tool, attempt, "escalated", kind, msg, ctx)
                eid = escalate(f"{tool}_post_commit", f"{tool} failed after an irreversible step: {msg}",
                               thread_id=thread_id, company_id=company_id)
                return ToolResult(False, "escalated", None, attempt, attempt - 1, msg, kind, eid)
            if kind == "unknown":
                _log(tool, attempt, "unknown", kind, msg, ctx)
                eid = escalate(f"{tool}_unknown", f"{tool}: result unknown, not repeated: {msg}",
                               thread_id=thread_id, company_id=company_id)
                return ToolResult(False, "unknown", None, attempt, attempt - 1, msg, kind, eid)
            if kind == "permanent":
                _log(tool, attempt, "aborted", kind, msg, ctx)
                emit("tool_aborted", f"{tool} aborted (permanent error, no retry): {msg}",
                     thread_id=thread_id, company_id=company_id, tool=tool)
                eid = escalate(f"{tool}_permanent", f"{tool} failed permanently: {msg}",
                               thread_id=thread_id, company_id=company_id)
                return ToolResult(False, "aborted", None, attempt, attempt - 1, msg, kind, eid)
            allowed = pol.retries_item if kind == "item" else max(3, pol.retries_transient) if QUOTA.search(msg) else pol.retries_transient
            if attempt <= allowed:
                _log(tool, attempt, "retry", kind, msg, ctx)
                # a per-minute limit needs a real pause; other hiccups only a moment
                SLEEP((8, 20, 35)[min(attempt - 1, 2)] if QUOTA.search(msg) else pol.backoff_s * attempt)
                continue
            # retries exhausted
            if pol.on_exhausted == "skip":
                _log(tool, attempt, "skipped", kind, msg, ctx)
                emit("tool_skipped", f"{tool} skipped after {attempt} attempts: {msg}",
                     thread_id=thread_id, company_id=company_id, tool=tool)
                return ToolResult(False, "skipped", None, attempt, attempt - 1, msg, kind)
            if pol.on_exhausted == "escalate":
                _log(tool, attempt, "escalated", kind, msg, ctx)
                eid = escalate(f"{tool}_failed", f"{tool} still failing after {attempt} attempts: {msg}",
                               thread_id=thread_id, company_id=company_id)
                return ToolResult(False, "escalated", None, attempt, attempt - 1, msg, kind, eid)
            _log(tool, attempt, "failed", kind, msg, ctx)
            return ToolResult(False, "failed", None, attempt, attempt - 1, msg, kind)
