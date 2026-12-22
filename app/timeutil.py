"""Time helpers. Everything is stored in UTC; IST is only for display and slot rules."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.constants import MY_TZ

UTC = timezone.utc
IST = ZoneInfo(MY_TZ)

_now_override: datetime | None = None


def utcnow() -> datetime:
    return _now_override or datetime.now(UTC)


def set_now(dt: datetime | None) -> None:
    """Fake clock for tests and evals."""
    global _now_override
    _now_override = as_utc(dt) if dt else None


def advance(minutes: float) -> None:
    global _now_override
    _now_override = utcnow() + timedelta(minutes=minutes)


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def to_ist(dt: datetime) -> datetime:
    return as_utc(dt).astimezone(IST)


def fmt_ist(dt: datetime) -> str:
    """'Tue 23 Dec, 3:00 pm IST'"""
    d = to_ist(dt)
    h = d.strftime("%I").lstrip("0") or "12"
    return f"{d.strftime('%a %d %b')}, {h}:{d.strftime('%M')} {d.strftime('%p').lower()} IST"


def fmt_slot(start: datetime, minutes: int) -> str:
    s, e = to_ist(start), to_ist(start + timedelta(minutes=minutes))
    def t(d):
        h = d.strftime("%I").lstrip("0") or "12"
        return f"{h}:{d.strftime('%M')} {d.strftime('%p').lower()}"
    return f"{s.strftime('%a %d %b')}, {t(s)} - {t(e)} IST"
