"""What each page needs to know, worked out from the permanent record."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median

from assay.config import Config
from assay.core_sample.core import in_tenths
from assay.market_calendar import NEW_YORK, next_session, session_close
from assay.ops import shadow
from assay.ops.ledger import Mark, PublicClose, Strike
from assay.ops.state import State
from assay.record import Run, Specimen
from assay.research.summary import Results
from assay.site.figures import Hole

#: A healthy night's work is finished long before this many hours after the close.
_OVERDUE_AFTER = timedelta(hours=18)


@dataclass(frozen=True, slots=True)
class Silence:
    """How long it has been since anything was good enough."""

    days: int
    since: date  # The day before the first silent one, so a page can keep counting by itself.
    last: Strike | None


def silence(state: State, today: date) -> Silence | None:
    if state.opened is None:
        return None
    last = max(state.ledger.strikes(), key=lambda s: s.session, default=None)
    since = last.session if last else state.opened - timedelta(days=1)
    return Silence(max(0, (today - since).days), since, last)


@dataclass(frozen=True, slots=True)
class Status:
    """Shadow or live, how the last attempt went, and when the next run should have finished."""

    live: bool
    live_since: date | None
    trial_since: date | None
    earliest_live: date | None
    held_back: tuple[str, ...]  # Why the trial has not been passed although it is long enough.
    finished: datetime | None
    due: datetime | None
    trouble: tuple[str, ...]  # What went wrong, when the latest attempt was not healthy.
    trouble_on: date | None


def status(state: State, config: Config) -> Status:
    mode, good = state.mode, state.latest_healthy
    latest = state.runs[max(state.runs)] if state.runs else None
    failed = latest if latest and not latest.healthy else None
    review = shadow.review(mode, state.runs, latest.session, config.shadow) if latest else None
    return Status(
        live=mode.live_since is not None,
        live_since=mode.live_since,
        trial_since=mode.trial_since,
        earliest_live=mode.earliest_live(config.shadow),
        held_back=review.problems if review and not mode.live_since else (),
        finished=good.finished_at if good else None,
        due=session_close(next_session(good.session)) + _OVERDUE_AFTER if good else None,
        trouble=failed.attempts[-1].problems if failed else (),
        trouble_on=failed.session if failed else None,
    )


@dataclass(frozen=True, slots=True)
class Core:
    """A finalist as shown in a tray, with a note when its page was written on an earlier day."""

    specimen: Specimen
    still: str | None = None


def tray(state: State, run: Run) -> list[Core]:
    cores = []
    for f in run.finalists:
        page = state.specimens[f.specimen]
        note = f"Grade now {in_tenths(f.grade)}." if page.session != run.session else None
        cores.append(Core(page, note))
    return cores


def holes(state: State, limit: int) -> list[Hole]:
    """The best grade of each recent session that turned up at least one finalist."""
    runs = [state.runs[d] for d in sorted(state.runs) if state.runs[d].finalists]
    return [
        Hole(run.session, best.grade, best.ticker, best.struck, f"specimens/{best.specimen}/")
        for run in runs[-limit:]
        for best in run.finalists[:1]
    ]


@dataclass(frozen=True, slots=True)
class Result:
    days: int
    due: date
    mark: Mark | None


@dataclass(frozen=True, slots=True)
class Entry:
    """One line of the ledger."""

    strike: Strike
    page: str | None
    close: PublicClose | None  # On the night it was struck.
    start: PublicClose | None  # The next close, which its results are measured from.
    start_day: date
    results: tuple[Result, ...]


@dataclass(frozen=True, slots=True)
class Average:
    """The typical result at one distance, shown only once there are enough of them."""

    days: int
    count: int
    stock: float
    benchmark: float
    excess: float
    ahead: int


def entries(state: State, config: Config) -> list[Entry]:
    ledger = state.ledger
    marks = {(m.strike_id, m.days): m for m in ledger.marks()}
    closes = {(c.strike_id, c.on): c for c in ledger.closes()}
    out = []
    for strike in reversed(ledger.strikes()):
        start_day = next_session(strike.session)
        out.append(
            Entry(
                strike=strike,
                page=strike.id if strike.id in state.specimens else None,
                close=closes.get((strike.id, strike.session)),
                start=closes.get((strike.id, start_day)),
                start_day=start_day,
                results=tuple(
                    Result(d, strike.session + timedelta(days=d), marks.get((strike.id, d)))
                    for d in config.ledger.grade_after_days
                ),
            )
        )
    return out


def averages(state: State, config: Config) -> list[Average]:
    out = []
    for days in config.ledger.grade_after_days:
        marks = [m for m in state.ledger.marks() if m.days == days]
        if len(marks) < config.ledger.min_results_to_average:
            continue
        out.append(
            Average(
                days=days,
                count=len(marks),
                stock=median(m.stock_return for m in marks),
                benchmark=median(m.benchmark_return for m in marks),
                excess=median(m.excess for m in marks),
                ahead=sum(m.excess > 0 for m in marks),
            )
        )
    return out


@dataclass(frozen=True, slots=True)
class Trials:
    """The backtest, once its held-out years have been scored."""

    held_out: Results
    development: Results
    outdated: bool  # Whether a threshold has changed since.


def trials(folder: Path, config: Config) -> Trials | None:
    if not (folder / "held-out.json").exists():
        return None
    held_out, development = (
        Results.load(folder / f"{name}.json") for name in ("held-out", "development")
    )
    return Trials(held_out, development, held_out.config != config.fingerprint())


def new_york_day(now: datetime) -> date:
    return now.astimezone(NEW_YORK).date()
