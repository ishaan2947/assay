from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import exchange_calendars as xcals
import pytest

from assay import market_calendar as cal

START, END = date(2010, 1, 4), date(2027, 11, 30)


@pytest.fixture(scope="module")
def nyse() -> xcals.ExchangeCalendar:
    return xcals.get_calendar("XNYS", start=START.isoformat(), end=END.isoformat())


def test_every_session_matches_an_independent_calendar(nyse: xcals.ExchangeCalendar) -> None:
    theirs = {ts.date() for ts in nyse.sessions}
    ours = set(cal.sessions_between(START, END))
    assert ours == theirs


def test_every_close_matches_an_independent_calendar(nyse: xcals.ExchangeCalendar) -> None:
    mismatched = [
        ts.date()
        for ts, close in nyse.closes.items()
        if cal.session_close(ts.date()) != close.to_pydatetime()
    ]
    assert mismatched == []


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # 16:30 New York in winter is 21:30 UTC, and in summer 20:30 UTC.
        (datetime(2026, 1, 13, 21, 30, tzinfo=UTC), date(2026, 1, 13)),
        (datetime(2026, 7, 14, 20, 30, tzinfo=UTC), date(2026, 7, 14)),
        # The same UTC time is before the winter close, so the previous session is the answer.
        (datetime(2026, 1, 13, 20, 30, tzinfo=UTC), date(2026, 1, 12)),
        # A run delayed past midnight UTC, or even past midnight New York, keeps its session.
        (datetime(2026, 1, 14, 3, 0, tzinfo=UTC), date(2026, 1, 13)),
        (datetime(2026, 1, 14, 9, 0, tzinfo=UTC), date(2026, 1, 13)),
        # Weekends and holidays fall back to the last real session.
        (datetime(2026, 1, 18, 12, 0, tzinfo=UTC), date(2026, 1, 16)),
        (datetime(2026, 1, 19, 23, 0, tzinfo=UTC), date(2026, 1, 16)),
        # Early close: 13:00 New York on Christmas Eve is 18:00 UTC.
        (datetime(2026, 12, 24, 18, 5, tzinfo=UTC), date(2026, 12, 24)),
        (datetime(2026, 12, 24, 17, 55, tzinfo=UTC), date(2026, 12, 23)),
    ],
)
def test_latest_completed_session(now: datetime, expected: date) -> None:
    assert cal.latest_completed_session(now) == expected


def test_settle_time_delays_the_session() -> None:
    just_closed = cal.session_close(date(2026, 1, 13)) + timedelta(minutes=10)
    assert cal.latest_completed_session(just_closed) == date(2026, 1, 13)
    assert cal.latest_completed_session(just_closed, settle_minutes=30) == date(2026, 1, 12)


def test_naive_datetimes_are_refused() -> None:
    with pytest.raises(ValueError, match="aware"):
        cal.latest_completed_session(datetime(2026, 1, 13, 21, 30))  # noqa: DTZ001


def test_next_and_previous_step_over_a_long_weekend() -> None:
    assert cal.next_session(date(2026, 1, 16)) == date(2026, 1, 20)
    assert cal.previous_session(date(2026, 1, 20)) == date(2026, 1, 16)
