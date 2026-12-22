"""Google OAuth: a refresh token from the environment is exchanged for short-lived access tokens (memory only).
Get the refresh token once with `python -m app.google_login`."""
from __future__ import annotations

import threading
import time

import httpx

from app.config import settings
from app.tools import PermanentError, raise_for

SCOPES = ["https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/calendar.freebusy"]
_tok = {"v": None, "exp": 0.0}
_lock = threading.Lock()


def configured() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret and settings.google_refresh_token)


def access_token() -> str:
    if not configured():
        raise PermanentError("Google is not connected (set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN)")
    with _lock:
        if _tok["v"] and time.time() < _tok["exp"] - 60:
            return _tok["v"]
        r = httpx.post("https://oauth2.googleapis.com/token", timeout=20, data={
            "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
            "refresh_token": settings.google_refresh_token, "grant_type": "refresh_token"})
        raise_for(r)
        d = r.json()
        _tok.update(v=d["access_token"], exp=time.time() + int(d.get("expires_in", 3600)))
        return _tok["v"]


def request(method: str, url: str, **kw) -> httpx.Response:
    kw.setdefault("timeout", 25)
    r = httpx.request(method, url, headers={"Authorization": f"Bearer {access_token()}"}, **kw)
    if r.status_code == 401:                 # expired early: refresh once
        _tok["exp"] = 0
        r = httpx.request(method, url, headers={"Authorization": f"Bearer {access_token()}"}, **kw)
    return r
