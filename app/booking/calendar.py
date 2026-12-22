"""Calendar providers: Google Calendar (real) and an in-memory fake. The invitee is always constants.RECIPIENT."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from urllib.parse import quote

from app.config import settings
from app.constants import CALL_MINUTES, MY_TZ, RECIPIENT
from app.mail import google_auth as G
from app.timeutil import as_utc
from app.tools import ToolError, raise_for

API = "https://www.googleapis.com/calendar/v3"


def event_id(thread_id: str, start: datetime, attempt: int = 0) -> str:
    """Deterministic, so retrying a booking that already went through cannot create a second event."""
    return "sp" + hashlib.sha1(f"{thread_id}|{as_utc(start).isoformat()}|{attempt}".encode()).hexdigest()


class GoogleCalendar:
    name = "google"

    @property
    def _base(self) -> str:
        return f"{API}/calendars/{quote(settings.calendar_id, safe='')}/events"

    def busy(self, a: datetime, b: datetime) -> list[tuple[datetime, datetime]]:
        r = G.request("POST", f"{API}/freeBusy", json={"timeMin": as_utc(a).isoformat(), "timeMax": as_utc(b).isoformat(),
                                                       "items": [{"id": settings.calendar_id}]})
        raise_for(r)
        cal = r.json()["calendars"][settings.calendar_id]
        if cal.get("errors"):
            raise ToolError(f"calendar unreadable: {cal['errors'][0].get('reason')}", kind="permanent")
        return [(datetime.fromisoformat(x["start"].replace("Z", "+00:00")), datetime.fromisoformat(x["end"].replace("Z", "+00:00")))
                for x in cal.get("busy", [])]

    @staticmethod
    def _times(start: datetime) -> dict:
        s = as_utc(start)
        return {"start": {"dateTime": s.isoformat(), "timeZone": MY_TZ},
                "end": {"dateTime": (s + timedelta(minutes=CALL_MINUTES)).isoformat(), "timeZone": MY_TZ}}

    def book(self, eid: str, start: datetime, title: str, description: str) -> dict:
        body = {"id": eid, "summary": title, "description": description, **self._times(start),
                "attendees": [{"email": RECIPIENT}],
                "conferenceData": {"createRequest": {"requestId": eid, "conferenceSolutionKey": {"type": "hangoutsMeet"}}}}
        r = G.request("POST", self._base, params={"sendUpdates": "all", "conferenceDataVersion": 1}, json=body)
        if r.status_code == 409:                      # an earlier attempt already created it
            r = G.request("GET", f"{self._base}/{eid}")
        raise_for(r)
        d = r.json()
        return {"id": d["id"], "link": d.get("hangoutLink")}

    def move(self, eid: str, start: datetime) -> None:
        raise_for(G.request("PATCH", f"{self._base}/{eid}", params={"sendUpdates": "all"}, json=self._times(start)))

    def cancel(self, eid: str) -> None:
        r = G.request("DELETE", f"{self._base}/{eid}", params={"sendUpdates": "all"})
        if r.status_code not in (404, 410):
            raise_for(r)


class FakeCalendar:
    name = "fake"

    def __init__(self, busy: list | None = None):
        self.extra = list(busy or [])
        self.events: dict[str, dict] = {}

    def busy(self, a, b):
        return self.extra + [(e["start"], e["start"] + timedelta(minutes=CALL_MINUTES)) for e in self.events.values()]

    def book(self, eid, start, title, description):
        self.events.setdefault(eid, {"start": as_utc(start), "title": title, "attendees": [RECIPIENT], "description": description})
        return {"id": eid, "link": f"https://meet.google.com/fake-{eid[2:8]}"}

    def move(self, eid, start):
        self.events[eid]["start"] = as_utc(start)

    def cancel(self, eid):
        self.events.pop(eid, None)


_cal = None


def calendar():
    global _cal
    if _cal is None:
        _cal = FakeCalendar() if settings.calendar_provider == "fake" else GoogleCalendar()
    return _cal


def set_calendar(c) -> None:
    global _cal
    _cal = c
