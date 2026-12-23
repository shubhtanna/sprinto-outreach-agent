"""Slot rules and time parsing. All code, no model: 30 minutes, weekdays, 10:00-18:00 IST, never back to back.

Partitions covered: inside window | starts 09:30 / ends 18:30 | weekend | past / too soon | touching another call |
within the buffer | held for another prospect | given in another time zone.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.config import settings
from app.constants import BUFFER_MINUTES, CALL_MINUTES, CALL_WINDOW_END, CALL_WINDOW_START
from app.timeutil import IST, UTC, as_utc, fmt_slot, to_ist, utcnow

Busy = list[tuple[datetime, datetime]]
DUR = timedelta(minutes=CALL_MINUTES)
BUF = timedelta(minutes=BUFFER_MINUTES)


def problem(start: datetime, busy: Busy, now: datetime | None = None, notice: int | None = None) -> str | None:
    """Why this start time can't be booked, or None if it can. `notice` (minutes) is shorter when moving a call that is
    already in the diary: everyone is ready for it anyway."""
    now = now or utcnow()
    start = as_utc(start)
    s, e = to_ist(start), to_ist(start + DUR)
    if start < now + timedelta(minutes=settings.min_notice_minutes if notice is None else notice):
        return "too_soon"
    if s.weekday() >= 5:
        return "weekend"
    if s.time() < time(*CALL_WINDOW_START) or e.time() > time(*CALL_WINDOW_END) or e.date() != s.date():
        return "outside_hours"
    if s.date() > to_ist(now).date() + timedelta(days=60):
        return "too_far"
    for b0, b1 in busy:
        b0, b1 = as_utc(b0), as_utc(b1)
        if start < b1 and start + DUR > b0:
            return "taken"
        if start < b1 + BUF and start + DUR + BUF > b0:
            return "back_to_back"
    return None


def valid_slots(busy: Busy, now: datetime | None = None, days: int | None = None) -> list[datetime]:
    now = now or utcnow()
    d0, out = to_ist(now).date(), []
    for i in range((days or settings.max_ahead_days) + 1):
        d = d0 + timedelta(days=i)
        if d.strftime("%m-%d") in settings.holidays:
            continue
        t = datetime.combine(d, time(*CALL_WINDOW_START), IST)
        while t.time() <= time(17, 30):
            if problem(t, busy, now) is None:
                out.append(as_utc(t))
            t += timedelta(minutes=30)
    return out


@dataclass
class Want:
    """What the prospect asked for, as constraints."""
    exact: datetime | None = None             # a full date + time, in UTC
    day: date | None = None                   # IST date
    days: tuple[date, date] | None = None     # inclusive IST range ("next week")
    clock: time | None = None                 # a time with no day
    part: str | None = None                   # morning | afternoon | evening
    zone_named: bool = False
    avoid: tuple = ()                         # start times they have already turned down
    not_day: date | None = None               # "move it to another day": never the day they already have

    @property
    def empty(self) -> bool:
        return not (self.exact or self.day or self.days or self.clock or self.part)


def fits(start: datetime, w: Want) -> bool:
    s = to_ist(start)
    if w.not_day and s.date() == w.not_day:
        return False
    if w.day and s.date() != w.day:
        return False
    if w.days and not (w.days[0] <= s.date() <= w.days[1]):
        return False
    if w.part == "morning" and s.hour >= 12:
        return False
    if w.part == "afternoon" and not (12 <= s.hour < 17):
        return False
    if w.part == "evening" and s.hour < 16:
        return False
    return True


def choose(busy: Busy, want: Want | None = None, n: int = 3, now: datetime | None = None) -> list[datetime]:
    """Up to n slots that can all be booked, spread over at least 2 days; nearest to what was asked for."""
    now = now or utcnow()
    horizon = settings.max_ahead_days
    if want and (want.day or want.days or want.exact):
        far = want.day or (want.days[1] if want.days else to_ist(want.exact).date())
        horizon = min(60, max(horizon, (far - to_ist(now).date()).days + 5))
    pool = valid_slots(busy, now, horizon)
    if len({to_ist(s).date() for s in pool}) < 3:             # a busy week is no reason to send someone away: look further ahead
        pool = valid_slots(busy, now, max(horizon, 30))
    if want and want.avoid:
        gone = {as_utc(a) for a in want.avoid}
        fresh = [s for s in pool if s not in gone]
        if len({to_ist(s).date() for s in fresh}) < 2:       # nearly full: look further ahead instead of repeating ourselves
            fresh = [s for s in valid_slots(busy, now, horizon + 14) if s not in gone]
        pool = fresh
    if want and want.not_day:
        pool = [s for s in pool if to_ist(s).date() != want.not_day]
    if want and not want.empty:
        near = [s for s in pool if fits(s, want)]
        if near and (want.day or want.days or want.part) and not want.exact:   # noqa: SIM102
            pool_first = near
        else:
            pool_first = []
        target = want.exact
        if target is None and want.clock and pool:
            pool.sort(key=lambda s: (abs(_mins(to_ist(s).time()) - _mins(want.clock)), s))
            return _spread(pool, n, by_time=False)
        if target is None and want.day:
            target = as_utc(datetime.combine(want.day, want.clock or time(13, 0), IST))
        if pool_first:
            got = _spread(pool_first, n)
            if len(got) < n:
                rest = [s for s in pool if s not in got and s > max(got)]
                got += _spread(rest, n - len(got))
            return sorted(got)
        if target is not None:
            # nearest day first, then the time of day they asked for: "Saturday 11am" -> 11am on the closest weekdays
            t = to_ist(target)
            pool.sort(key=lambda s: (abs((to_ist(s).date() - t.date()).days), abs(_mins(to_ist(s).time()) - _mins(t.time()))))
            return sorted(_spread(pool, n, by_time=False))
    return _spread(pool, n)


def _mins(t: time) -> int:
    return t.hour * 60 + t.minute


def _spread(pool: list[datetime], n: int, by_time: bool = True) -> list[datetime]:
    """At most 2 per day, at least 2 hours apart on the same day."""
    picked: list[datetime] = []
    for gap_h, per_day in ((3, 1), (2, 2), (1, 3)):
        for s in (sorted(pool) if by_time else pool):
            if len(picked) >= n:
                break
            same = [p for p in picked if to_ist(p).date() == to_ist(s).date()]
            if s in picked or len(same) >= per_day or any(abs((s - p).total_seconds()) < gap_h * 3600 for p in same):
                continue
            # vary the time of day so three offers aren't all at 10:00
            if by_time and gap_h == 3 and picked and to_ist(s).hour == to_ist(picked[-1]).hour and \
                    any(to_ist(x).date() == to_ist(s).date() and to_ist(x).hour >= 14 for x in pool) and to_ist(s).hour < 14:
                continue
            picked.append(s)
    return sorted(picked) if by_time else picked


def render(starts: list[datetime]) -> str:
    return "\n".join(f"{i}. {fmt_slot(s, CALL_MINUTES)}" for i, s in enumerate(starts, 1))


# --------------------------------------------------------------------------- reading times out of a reply

DAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
        "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
ZONES = {"ist": "Asia/Kolkata", "india time": "Asia/Kolkata", "est": "America/New_York", "edt": "America/New_York",
         "et": "America/New_York", "eastern": "America/New_York", "cst": "America/Chicago", "ct": "America/Chicago",
         "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles", "pt": "America/Los_Angeles", "pacific": "America/Los_Angeles",
         "gmt": "UTC", "utc": "UTC", "bst": "Europe/London", "uk time": "Europe/London", "london": "Europe/London",
         "cet": "Europe/Berlin", "cest": "Europe/Berlin", "sgt": "Asia/Singapore", "singapore": "Asia/Singapore",
         "gst": "Asia/Dubai", "dubai": "Asia/Dubai"}
DAY_RE = re.compile(r"\b(" + "|".join(sorted(DAYS, key=len, reverse=True)) + r")\b", re.I)
DATE_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|"
                     r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
CLOCK_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b|\b(?:at|around|by)\s+(\d{1,2})\b(?![:.]\d|\s*(?:am|pm|people|min|employees|%))", re.I)
NEGATED = re.compile(r"\b(?:(?<!why )not|can'?t|cannot|won'?t|isn'?t|doesn'?t work|no good)\b[^.,;!?\n]*", re.I)


HOUR = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}


def _plain_times(t: str) -> str:
    """Rewrite spoken times and numeric dates so the patterns below see them: 'half past 3' -> 'at 3:30', '28/12' -> '28 dec'."""
    h = r"(\d{1,2}|" + "|".join(HOUR) + ")"
    num = lambda x: HOUR.get(x.lower()) or int(x)                       # noqa: E731

    def rel(m):
        kind, n = m.group(1).lower(), num(m.group(2))
        hh, mm = (n, 30) if "past" in kind and "half" in kind else (n, 15) if "past" in kind else ((n - 2) % 12 + 1, 45)
        return f"at {hh + 12 if hh <= 6 else hh}:{mm:02}"
    t = re.sub(rf"\b(half past|quarter past|quarter to)\s+{h}\b", rel, t, flags=re.I)
    t = re.sub(rf"\b{h}\s*(?:-?\s*ish\b|o'?\s?clock\b|h\b(?!\w))", lambda m: f"at {num(m.group(1))}", t, flags=re.I)
    t = re.sub(rf"\b(?:at|around|by)\s+({'|'.join(HOUR)})\b", lambda m: f"at {num(m.group(1))}", t, flags=re.I)
    names = list(MONTHS)

    def dm(m):
        a, b = int(m.group(1)), int(m.group(2))
        d, mo = (b, a) if b > 12 >= a else (a, b)                       # day first, as in India, unless that can't be
        return f"{d} {names[mo - 1]}" if 1 <= mo <= 12 and 1 <= d <= 31 else m.group(0)
    return re.sub(r"(?<![\d:.])(\d{1,2})[/.](\d{1,2})(?:[/.]\d{2,4})?(?![\d:])(?!\s*(?:am|pm)\b)", lambda m: dm(m) if "/" in m.group(0) else m.group(0), t)


def parse_want(text: str, now: datetime | None = None) -> Want:
    now = now or utcnow()
    today = to_ist(now).date()
    text = _plain_times(text)
    # "Tuesday doesn't work, Wednesday 3pm?" -> keep Wednesday only
    t = re.sub(r"\b[A-Za-z]+day\b[^.,;!?\n]{0,20}?(?:doesn'?t|does not|won'?t|isn'?t|is not)\b[^.,;!?\n]*", " ", text)
    t = NEGATED.sub(" ", t)
    low = t.lower()
    w = Want()
    zone = IST
    for k, z in ZONES.items():
        if re.search(rf"\b{re.escape(k)}\b", low):
            zone, w.zone_named = ZoneInfo(z), True
            break
    m = DATE_RE.search(t)
    if m:
        dd, mon = (int(m.group(1)), m.group(2)) if m.group(1) else (int(m.group(4)), m.group(3))
        try:
            d = date(today.year, MONTHS[mon.lower()[:3]], dd)
            w.day = d if d >= today - timedelta(days=30) else date(today.year + 1, d.month, d.day)
        except ValueError:
            pass
        if w.day and re.search(r"\b(?:after|from|not before|post|beyond)\s+(?:the\s+)?" + re.escape(m.group(0)), t, re.I):
            first = w.day + timedelta(days=0 if re.search(r"\bfrom\s", t, re.I) else 1)
            w.day, w.days = None, (first, first + timedelta(days=9))     # "after 15 January" is a range, not that day
    elif re.search(r"\bday after tomorrow\b", low):
        w.day = today + timedelta(days=2)
    elif re.search(r"\btomorrow\b|\btmrw\b", low):
        w.day = today + timedelta(days=1)
    elif re.search(r"\btoday\b|\bright now\b|\bnow\?", low):
        w.day = today
    else:
        dm = DAY_RE.search(t)
        if dm:
            delta = (DAYS[dm.group(1).lower()] - today.weekday()) % 7 or 7
            if re.search(r"\bnext\s+" + dm.group(1), low, re.I) and delta < 7 - today.weekday():
                delta += 7                            # "next Friday" said on a Tuesday = Friday of next week
            w.day = today + timedelta(days=delta)
        elif re.search(r"\bnext year\b|\bnew year\b", low):
            jan = date(today.year + 1, 1, 1)
            w.days = (jan, jan + timedelta(days=10))
        elif re.search(r"\bnext month\b", low):
            nm = date(today.year + today.month // 12, today.month % 12 + 1, 1)
            w.days = (nm, nm + timedelta(days=10))
        elif re.search(r"\bnext week\b", low):
            mon0 = today + timedelta(days=7 - today.weekday())
            w.days = (mon0, mon0 + timedelta(days=4))
        elif re.search(r"\bthis week\b", low):
            w.days = (today, today + timedelta(days=max(0, 4 - today.weekday())))
    for p, rx in (("morning", r"\bmorning\b|\bbefore (?:noon|lunch)\b"), ("afternoon", r"\bafternoon\b|\bafter lunch\b"),
                  ("evening", r"\bevening\b|\blate(?:r)? in the day\b")):
        if re.search(rx, low):
            w.part = p
            break
    soon = re.search(r"\bin (?:the next )?(\d{1,3}|an?|half an) ?(min(?:ute)?s?|hours?|hrs?)\b", low)
    if soon and not re.search(r"\b(?:reply|respond|get back|free up)\b", low):
        k = 1 if soon.group(1).startswith("a") else 0.5 if soon.group(1).startswith("half") else int(soon.group(1))
        w.exact = as_utc(now) + timedelta(minutes=k * (60 if soon.group(2).startswith("h") else 1))
        w.day = to_ist(w.exact).date()
        return w
    c = CLOCK_RE.search(t)
    clock = None
    if c:
        h = int(c.group(1) or c.group(4) or c.group(6))
        mi = int(c.group(2) or 0)
        ap = (c.group(3) or c.group(5) or "").lower()
        if h <= 23 and mi < 60:
            if ap == "pm" and h < 12:
                h += 12
            elif ap == "am" and h == 12:
                h = 0
            elif not ap and 1 <= h <= 6:              # "at 3" for a daytime call means 15:00
                h += 12
            clock = time(h, mi)
    elif re.search(r"\bnoon\b|\bmidday\b", low):
        clock = time(12, 0)
    if clock:
        if w.day:
            w.exact = as_utc(datetime.combine(w.day, clock, zone))
            w.day = to_ist(w.exact).date()
        else:
            w.clock = clock if zone is IST else datetime.combine(today, clock, zone).astimezone(IST).time()
    return w


ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3}


def parse_choice(text: str, offered: list[tuple[int, datetime]], now: datetime | None = None) -> tuple[str, object]:
    """Match a reply against the offered slots.
    -> ("pick", n) | ("clarify", [n, ...]) | ("counter", Want) | ("none_work", Want) | ("unclear", None)"""
    low = text.lower().strip()
    ns = {n for n, _ in offered}
    none_work = bool(re.search(r"\bnone (?:of (?:these|those|them) )?work|\b(?:these|those) (?:times )?(?:don'?t|do not) work|"
                               r"\bneither\b|\bother (?:times?|options?|slots?)\b|\bdifferent (?:times?|day)\b", low))
    want = parse_want(text, now)
    if not none_work:
        nums = {int(x) for x in re.findall(r"\b(?:option|slot|number|no\.?|#)\s*#?(\d)\b", low)}
        nums |= {v for k, v in ORD.items() if re.search(rf"\b(?:the\s+)?{k}\s+(?:one|slot|option|time)\b|^\W*(?:the\s+)?{k}\b(?!\s+\w+day)", low)}
        m = re.match(r"^\W*(?:let'?s (?:do|go with)|i'?ll take|yes,?|ok(?:ay)?,?|sure,?|great,?)?\s*#?([1-9])(?![\d:]|\.\d|\s*(?:am|pm)\b)(?:\W|$)", low)
        if m:
            nums.add(int(m.group(1)))
        nums |= {int(x) for x in re.findall(r"(?<!at )(?<![\d:.])\b([1-9])\s+(?:works|suits|please|is (?:good|fine|great|perfect))\b", low)}
        if re.search(r"\blast one\b", low) and offered:
            nums.add(max(ns))
        out = {int(x) for x in re.findall(r"\b(?:not|except|but not|neither|nor)\s+(?:option |slot |number )?([1-9])\b", low)}
        if out and offered:                            # "not 1, not 2" leaves 3
            left = sorted(ns - out)
            return ("pick", left[0]) if len(left) == 1 else ("clarify", left or sorted(ns))
        if len(nums) == 1:
            n = nums.pop()
            if n not in ns:
                return "unclear", None
            start = dict(offered)[n]
            if want.day and to_ist(start).date() != want.day:
                return "clarify", sorted(ns)          # "slot two, Wednesday" but slot 2 is Thursday
            return "pick", n
        if len(nums) > 1:
            return "clarify", sorted(nums & ns) or sorted(ns)
    if want.exact:
        hit = [n for n, s in offered if as_utc(s) == want.exact]
        return ("pick", hit[0]) if hit else ("counter", want)
    if want.day or want.clock or want.part or want.days:
        hit = [n for n, s in offered if fits(s, want) and (not want.clock or to_ist(s).time() == want.clock)]
        if none_work:
            return "none_work", want
        if len(hit) == 1:
            return "pick", hit[0]
        if len(hit) > 1:
            return "clarify", hit
        return "counter", want
    if none_work:
        return "none_work", want
    if offered and re.search(r"^\W*(?:any|either|whichever|anything|you (?:pick|choose|decide))\W*$|\b(?:any|either|all) (?:of (?:them|these|those) )?(?:works?|is fine|are fine|is good|time)\b|"
                             r"\bwhatever (?:works|suits)\b|\byou (?:pick|choose)\b", low):
        return "pick", min(ns)
    return "unclear", None


def match_requested(want: Want, busy: Busy, now: datetime | None = None) -> tuple[datetime | None, str | None]:
    """(start, None) if the exact requested time can be booked; otherwise (None, why)."""
    if not want.exact:
        return None, "no_exact_time"
    why = problem(want.exact, busy, now)
    return (want.exact, None) if why is None else (None, why)


__all__ = ["UTC", "problem", "valid_slots", "choose", "render", "parse_want", "parse_choice", "match_requested", "Want"]
