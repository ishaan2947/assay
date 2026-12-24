"""NYSE trading sessions, worked out from the exchange's published holiday rules.

The rules cover every scheduled closure. Unscheduled ones (a day of mourning, a hurricane) cannot be
known in advance, so ``UNSCHEDULED_CLOSURES`` lists those already announced and the pipeline also
confirms each session against real price data before trusting it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")

REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)

UNSCHEDULED_CLOSURES: frozenset[date] = frozenset(
    {
        date(2012, 10, 29),  # Hurricane Sandy
        date(2012, 10, 30),  # Hurricane Sandy
        date(2018, 12, 5),  # National day of mourning, George H. W. Bush
        date(2025, 1, 9),  # National day of mourning, Jimmy Carter
    }
)

_SATURDAY, _SUNDAY = 5, 6


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    first_of_next = date(year + month // 12, month % 12 + 1, 1)
    last = first_of_next - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Gregorian Easter by the anonymous (Meeus/Jones/Butcher) algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def _observed(day: date) -> date:
    if day.weekday() == _SATURDAY:
        return day - timedelta(days=1)
    if day.weekday() == _SUNDAY:
        return day + timedelta(days=1)
    return day


@lru_cache(maxsize=64)
def holidays(year: int) -> frozenset[date]:
    """Full-day scheduled closures that fall in ``year``."""
    days = {
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        _easter(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        _observed(date(year, 12, 25)),
    }
    if year >= 2022:
        days.add(_observed(date(year, 6, 19)))  # Juneteenth
    # A Saturday New Year's Day is not observed on the Friday, which closes the old year's books.
    new_year = date(year, 1, 1)
    if new_year.weekday() != _SATURDAY:
        days.add(_observed(new_year))
    return frozenset(days)


def is_session(day: date) -> bool:
    """True when the NYSE held, or is scheduled to hold, a trading session."""
    return (
        day.weekday() < _SATURDAY
        and day not in holidays(day.year)
        and day not in UNSCHEDULED_CLOSURES
    )


def closing_time(day: date) -> time:
    """Scheduled closing time in New York, allowing for 1 p.m. early closes."""
    thanksgiving = _nth_weekday(day.year, 11, 3, 4)
    is_early = (
        day == thanksgiving + timedelta(days=1)
        or (day.month, day.day) == (12, 24)
        or ((day.month, day.day) == (7, 3) and day.weekday() != 4)
    )
    return EARLY_CLOSE if is_early else REGULAR_CLOSE


def previous_session(day: date) -> date:
    """The last session strictly before ``day``."""
    day -= timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return day


def next_session(day: date) -> date:
    """The first session strictly after ``day``."""
    day += timedelta(days=1)
    while not is_session(day):
        day += timedelta(days=1)
    return day


def sessions_between(start: date, end: date) -> list[date]:
    """Every session from ``start`` to ``end``, both ends included."""
    span = (end - start).days
    return [d for i in range(span + 1) if is_session(d := start + timedelta(days=i))]


def session_close(day: date) -> datetime:
    """The moment ``day``'s session closes, as an aware UTC datetime."""
    return datetime.combine(day, closing_time(day), NEW_YORK).astimezone(UTC)


def latest_completed_session(now: datetime, settle_minutes: int = 0) -> date:
    """The most recent session whose close is at least ``settle_minutes`` in the past.

    This is what makes late, early and duplicate cron runs harmless: the answer depends on the New
    York clock, not on when GitHub happened to start the job.
    """
    if now.tzinfo is None:
        raise ValueError("latest_completed_session needs an aware datetime")
    today = now.astimezone(NEW_YORK).date()
    if is_session(today) and now >= session_close(today) + timedelta(minutes=settle_minutes):
        return today
    return previous_session(today)
