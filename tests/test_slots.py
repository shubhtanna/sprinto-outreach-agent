from datetime import datetime, timedelta

import pytest

from app.booking import slots as S
from app.timeutil import IST, as_utc, to_ist

NOW = datetime(2026, 12, 23, 11, 0, tzinfo=IST)          # a Wednesday


def ist(d, h, m=0):
    return as_utc(datetime(2026, 12, d, h, m, tzinfo=IST))


@pytest.mark.parametrize("start,why", [
    (ist(24, 10), None), (ist(24, 17, 30), None), (ist(24, 9, 30), "outside_hours"), (ist(24, 18), "outside_hours"),
    (ist(26, 11), "weekend"), (ist(27, 11), "weekend"), (ist(23, 11, 30), "too_soon"), (ist(22, 11), "too_soon")])
def test_window(start, why):
    assert S.problem(start, [], as_utc(NOW)) == why


@pytest.mark.parametrize("h,m,why", [(13, 0, None), (13, 30, "back_to_back"), (14, 0, "taken"), (14, 30, "back_to_back"), (15, 0, None)])
def test_never_back_to_back(h, m, why):
    assert S.problem(ist(24, h, m), [(ist(24, 14), ist(24, 14, 30))], as_utc(NOW)) == why


def test_choose_is_always_valid_even_on_friday_evening():
    for now in (NOW, NOW + timedelta(days=2, hours=6), NOW + timedelta(days=3)):
        got = S.choose([], now=as_utc(now))
        assert len(got) == 3 and len({to_ist(x).date() for x in got}) >= 2
        assert all(S.problem(x, [], as_utc(now)) is None for x in got)


def test_full_calendar_offers_nothing():
    assert S.choose([(as_utc(NOW), as_utc(NOW) + timedelta(days=90))], now=as_utc(NOW)) == []


OFFER = [(1, ist(24, 11)), (2, ist(24, 15)), (3, ist(28, 14))]


@pytest.mark.parametrize("text,kind,val", [
    ("2 works", "pick", 2), ("Let's do slot 3", "pick", 3), ("the first one please", "pick", 1), ("Option 2 is good for me", "pick", 2),
    ("Monday works", "pick", 3), ("Thursday works", "clarify", [1, 2]), ("Thursday afternoon", "pick", 2), ("4 works", "unclear", None),
    ("3pm on Thursday", "pick", 2), ("either works", "pick", 1), ("slot 2, Monday", "clarify", [1, 2, 3]), ("ok", "unclear", None),
    ("2pm on Monday", "pick", 3), ("Yes, 1", "pick", 1), ("28 Dec at 2pm suits me", "pick", 3)])
def test_choice(text, kind, val):
    k, v = S.parse_choice(text, OFFER, as_utc(NOW))
    assert (k, v) == (kind, val)


@pytest.mark.parametrize("text,when", [
    ("How about Tuesday 4pm?", ist(29, 16)), ("Can we do tomorrow at 4:30 pm", ist(24, 16, 30)), ("Saturday 11am?", ist(26, 11)),
    ("Friday at 3", ist(25, 15)), ("Thursday doesn't work, Tuesday at 11am?", ist(29, 11)), ("30th December 12:30?", ist(30, 12, 30)),
    ("Monday 9am GMT", ist(28, 14, 30)), ("Monday 3pm EST", ist(29, 1, 30))])
def test_counter(text, when):
    w = S.parse_want(text, as_utc(NOW))
    assert w.exact == when, to_ist(w.exact) if w.exact else None


def test_vague_requests_become_constraints():
    k, w = S.parse_choice("None of these work, anything next week in the morning?", OFFER, as_utc(NOW))
    assert k == "none_work"
    got = S.choose([], w, now=as_utc(NOW))
    assert len(got) == 3 and all(to_ist(g).hour < 12 and 28 <= to_ist(g).day <= 31 for g in got)


def test_invalid_counter_gets_nearest_alternatives():
    w = S.parse_want("Saturday 11am?", as_utc(NOW))
    assert S.match_requested(w, [], as_utc(NOW)) == (None, "weekend")
    assert all(S.problem(x, [], as_utc(NOW)) is None for x in S.choose([], w, now=as_utc(NOW)))


def test_saturday_11am_gets_11am_on_the_nearest_weekdays_and_another_day_means_another_day():
    got = S.choose([], S.parse_want("Saturday 11am?", as_utc(NOW)), now=as_utc(NOW))
    assert [(to_ist(x).day, to_ist(x).hour) for x in got] == [(24, 11), (28, 11), (29, 11)]
    got = S.choose([], S.Want(not_day=to_ist(ist(24, 11)).date()), now=as_utc(NOW))
    assert len(got) == 3 and 24 not in {to_ist(x).day for x in got}


@pytest.mark.parametrize("text,when", [
    ("half past 3 on Monday", ist(28, 15, 30)), ("Monday 3-ish", ist(28, 15)), ("Monday quarter to five", ist(28, 16, 45)), ("28/12 at 15:00", ist(28, 15)),
    ("Monday at eleven", ist(28, 11)), ("29 Dec 2 o'clock", ist(29, 14)), ("12/28 at 3pm", ist(28, 15)), ("30/12, quarter past two", ist(30, 14, 15))])
def test_spoken_times(text, when):
    w = S.parse_want(text, as_utc(NOW))
    assert w.exact == when, w


def test_ranges_and_exclusions():
    d = lambda t: S.parse_want(t, as_utc(NOW)).days      # noqa: E731
    assert d("only after 15 January")[0].isoformat() == "2027-01-16" and d("next year")[0].year == 2027 and d("next month")[0].month == 1
    assert all(to_ist(x).date().isoformat() > "2027-01-15" for x in S.choose([], S.parse_want("after 15 January", as_utc(NOW)), now=as_utc(NOW)))
    assert S.parse_choice("not 1, not 2", OFFER, as_utc(NOW)) == ("pick", 3) and S.parse_choice("not 1", OFFER, as_utc(NOW)) == ("clarify", [2, 3])
