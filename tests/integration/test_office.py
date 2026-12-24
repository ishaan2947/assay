"""Weeks of simulated sessions: reruns, limits, crashes, and both ends of the shadow-mode trial."""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from assay import pipeline
from assay.alerts.email import Email
from assay.alerts.post import send_waiting
from assay.alerts.providers import DeliveryError
from assay.config import Config
from assay.data.http import ProviderError
from assay.demo import DemoMarket
from assay.market_calendar import next_session, sessions_between
from assay.office import Office, Outcome
from assay.ops.state import State
from assay.record import Specimen

MONDAY = date(2026, 12, 28)
SITE = "https://demo.example/assay"


def at(day: date, hour: int = 4) -> datetime:
    """The small hours of the morning after ``day``, when the run happens, in UTC."""
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC) + timedelta(days=1)


class Postbox:
    """Stands in for the email provider and remembers what it was given."""

    name = "test"
    deduplicates = True

    def __init__(self) -> None:
        self.sent: list[Email] = []
        self.fail = False

    def send(self, email: Email, to: str) -> str:
        if self.fail:
            raise DeliveryError("provider is down")
        self.sent.append(email)
        return f"receipt-{len(self.sent)}"


class World:
    """An office whose market survey is scripted, so that months pass in a second."""

    def __init__(self, config: Config, folder: Path, base: pipeline.Findings) -> None:
        self.config = config
        self.folder = folder
        self.base = base
        self.market = DemoMarket(ordinary=0)
        self.post = Postbox()
        self.strikes: tuple[str, ...] = ()
        self.error: Exception | None = None
        self.problems: tuple[str, ...] = ()

    def findings(self, session: date, *_: Any) -> pipeline.Findings:
        if self.error:
            raise self.error
        template = next(s for s in self.base.specimens if s.struck)
        made = tuple(self.specimen(template, ticker, session, i)
                     for i, ticker in enumerate(self.strikes))  # fmt: skip
        return dataclasses.replace(
            self.base, session=session, specimens=made, problems=self.problems
        )

    @staticmethod
    def specimen(template: Specimen, ticker: str, session: date, rank: int) -> Specimen:
        return template.model_copy(
            update={
                "id": f"{ticker}-{session}",
                "ticker": ticker,
                "cik": 1001 + "ABCDEFGHI".index(ticker[-1]),
                "session": session,
                "grade": template.grade - rank,
            }
        )

    @property
    def state(self) -> State:
        return State(self.folder, self.config)

    def work(self, session: date, trigger: Any = "schedule", **options: Any) -> Outcome:
        """A fresh process each time, exactly as on the build server."""
        self.market.today = session
        office = Office(
            self.config,
            self.state,
            self.market.edgar(),
            self.market.desk(self.folder.parent / "cache"),
            self.market.prices(),
        )
        return office.work(session, trigger, lambda: at(session), **options)

    def send(self, session: date, hour: int = 5) -> int:
        return send_waiting(
            self.state, self.config, self.market.prices(), self.post, "someone@example.com",
            SITE, lambda: at(session, hour),
        )  # fmt: skip

    def go_live(self) -> date:
        """Pass the trial with a clean record and return the first live session."""
        for day in sessions_between(MONDAY, MONDAY + timedelta(days=14)):
            assert self.work(day).healthy
        live = self.state.mode.live_since
        assert live is not None
        return live


@pytest.fixture
def world(
    config: Config, tmp_path: Path, assay_day: pipeline.Findings, monkeypatch: pytest.MonkeyPatch
) -> World:
    made = World(config, tmp_path / "state", assay_day)
    monkeypatch.setattr(pipeline, "run", made.findings)
    return made


def snapshot(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*.json*")}


# Shadow mode


def test_a_clean_trial_goes_live_by_itself(world: World) -> None:
    world.strikes = ("DEMOA",)
    outcomes = [world.work(d) for d in sessions_between(MONDAY, date(2027, 1, 11))]
    assert [o.went_live for o in outcomes] == [False] * (len(outcomes) - 1) + [True]
    assert world.state.mode.trial_since == MONDAY
    assert world.state.mode.live_since == date(2027, 1, 12)
    assert [s.mode for s in world.state.ledger.strikes()] == ["shadow"]
    assert world.state.outbox.letters == []
    assert world.send(date(2027, 1, 11)) == 0


def test_a_shaky_trial_stays_in_shadow_and_says_why(world: World) -> None:
    for day in sessions_between(MONDAY, date(2027, 1, 11)):
        world.error = ProviderError("alpaca", "HTTP 503") if day.day in (5, 6) else None
        outcome = world.work(day)
    assert outcome.review is not None
    assert outcome.review.due
    assert not outcome.went_live
    assert world.state.mode.live_since is None
    assert outcome.review.problems == (
        "8 of the last 10 scheduled runs were healthy, and 90% is needed. "
        "Missed or failed: 5 Jan, 6 Jan.",
        "2 scheduled runs in a row failed: 5 Jan, 6 Jan.",
    )


def test_it_recovers_once_two_clean_weeks_have_passed(world: World) -> None:
    for day in sessions_between(MONDAY, date(2027, 1, 22)):
        world.error = ProviderError("alpaca", "HTTP 503") if day.day in (5, 6) else None
        world.work(day)
    live = world.state.mode.live_since
    assert live is not None
    assert live > date(2027, 1, 12)


def test_runs_by_hand_neither_start_nor_pass_the_trial(world: World) -> None:
    for day in sessions_between(MONDAY, date(2027, 1, 15)):
        assert world.work(day, "manual").healthy
    assert world.state.mode.trial_since is None
    assert world.state.mode.live_since is None


def test_a_missed_schedule_is_noticed_even_if_someone_ran_it_by_hand(world: World) -> None:
    for day in sessions_between(MONDAY, date(2027, 1, 11)):
        world.work(day, "manual" if day.day in (7, 8) else "schedule")
    assert world.state.mode.live_since is None


# Reruns


def test_running_a_day_again_changes_nothing(world: World) -> None:
    world.strikes = ("DEMOA", "DEMOB")
    world.work(MONDAY)
    before = snapshot(world.folder)
    assert world.work(MONDAY).already_done
    assert snapshot(world.folder) == before


def test_even_a_forced_rerun_duplicates_nothing(world: World) -> None:
    live = world.go_live()
    world.strikes = ("DEMOA",)
    world.work(live)
    assert world.send(live) == 1
    ledger = snapshot(world.folder)["ledger.jsonl"]
    outbox = snapshot(world.folder)["outbox.jsonl"]
    for _ in range(3):
        assert not world.work(live, "manual", again=True).already_done
        assert world.send(live) == 0
    assert snapshot(world.folder)["ledger.jsonl"] == ledger
    assert snapshot(world.folder)["outbox.jsonl"] == outbox
    assert len(world.post.sent) == 1


# Limits


def test_two_strikes_on_one_day_send_one_email(world: World) -> None:
    live = world.go_live()
    world.strikes = ("DEMOA", "DEMOB")
    world.work(live)
    world.send(live)
    assert [e.subject.split()[2] for e in world.post.sent] == ["DEMOA,"]
    assert len(world.state.ledger.strikes()) == 2

    tomorrow = next_session(live)
    world.work(tomorrow)
    world.send(tomorrow)
    assert [e.subject.split()[2] for e in world.post.sent] == ["DEMOA,", "DEMOB,"]
    assert len(world.state.ledger.strikes()) == 2


def test_a_flood_of_strikes_still_means_two_emails_a_month(world: World) -> None:
    live = world.go_live()
    sent: list[tuple[date, str]] = []
    for day in sessions_between(live, live + timedelta(days=100)):
        world.strikes = tuple(f"DEMO{c}" for c in "ABCDEFGHI")
        world.work(day)
        if world.send(day):
            sent.append((day, world.post.sent[-1].subject.split()[2]))
    assert len(sent) == len(world.post.sent) == 8  # Never more than one a day, two a month.
    for i, (day, ticker) in enumerate(sent):
        earlier = sent[:i]
        assert sum((day - d).days < 30 for d, _ in earlier) < 2
        assert all((day - d).days >= 90 for d, t in earlier if t == ticker)


# Trouble


def test_a_crash_is_recorded_and_the_retry_completes_the_day(world: World) -> None:
    world.error = KeyError("someone@example.com")
    outcome = world.work(MONDAY)
    assert outcome.problems == ("Unexpected KeyError",)  # Never the detail, which may be private.
    assert not world.state.runs[MONDAY].healthy
    world.error = None
    assert world.work(MONDAY).healthy
    run = world.state.runs[MONDAY]
    assert [a.healthy for a in run.attempts] == [False, True]
    assert run.healthy_on_schedule


def test_poor_data_is_a_failure_and_never_a_strike(world: World) -> None:
    world.strikes = ("DEMOA",)
    world.problems = ("Only 50.0% of prices arrived, and 95% is needed.",)
    assert not world.work(MONDAY).healthy
    assert world.state.ledger.strikes() == []
    assert world.state.specimens == {}


def test_a_failed_send_is_finished_by_the_next_attempt(world: World) -> None:
    live = world.go_live()
    world.strikes = ("DEMOA",)
    world.work(live)
    world.post.fail = True
    with pytest.raises(DeliveryError):
        world.send(live)
    world.post.fail = False
    assert world.send(live, hour=6) == 1
    assert world.send(live, hour=7) == 0


def test_an_alert_that_waited_a_day_is_dropped_not_risked(world: World) -> None:
    live = world.go_live()
    world.strikes = ("DEMOA",)
    world.work(live)
    world.post.fail = True
    with pytest.raises(DeliveryError):
        world.send(live)
    world.post.fail = False
    assert world.send(next_session(live), hour=5) == 0
    assert world.state.outbox.letters[0].status == "abandoned"


# The ledger over time


def test_every_strike_is_graded_on_time_whatever_happened(world: World) -> None:
    world.strikes = ("DEMOA", "DEMOF")
    first = date(2026, 5, 4)
    world.work(first, "manual")
    world.strikes = ()
    for ago in (0, 1):
        world.work(date(2026, 12, 22) + timedelta(days=ago), "manual")
    marks = world.state.ledger.marks()
    assert sorted((m.strike_id[:5], m.days) for m in marks) == [
        (ticker, days) for ticker in ("DEMOA", "DEMOF") for days in (30, 90, 180)
    ]
    entry = next_session(first)
    for mark in marks:
        ticker = mark.strike_id[:5]
        due = first + timedelta(days=mark.days)
        assert due - timedelta(days=4) < mark.measured_on <= due
        real = world.market.close(ticker, mark.measured_on) / world.market.close(ticker, entry) - 1
        assert mark.stock_return == pytest.approx(real, abs=0.0051)
        assert round(mark.stock_return, 2) == mark.stock_return  # Whole percent only.
    assert min(m.stock_return for m in marks) < 0  # This one was a loser, and it is still here.


def test_strike_prices_are_published_once_the_sec_has_published_them(world: World) -> None:
    struck = date(2026, 9, 1)
    world.strikes = ("DEMOA",)
    world.work(struck, "manual")
    world.strikes = ()
    world.work(date(2026, 9, 21), "manual")
    assert world.state.ledger.closes() == []  # The file for early September is not out yet.
    for day in (date(2026, 10, 1), date(2026, 10, 2)):
        world.work(day, "manual")
    closes = world.state.ledger.closes()
    assert [(c.on, c.price) for c in closes] == [
        (day, world.market.close("DEMOA", day)) for day in (struck, next_session(struck))
    ]
    assert all(c.source.startswith("https://www.sec.gov/") for c in closes)


def test_nothing_private_is_ever_written_to_the_public_state(world: World) -> None:
    live = world.go_live()
    world.strikes = ("DEMOA",)
    world.work(live)
    world.send(live)
    everything = b"".join(snapshot(world.folder).values())
    assert b"@" not in everything
    price = f"{world.market.close('DEMOA', live):.2f}".encode()
    assert price.decode() in world.post.sent[0].text
    assert price not in everything
