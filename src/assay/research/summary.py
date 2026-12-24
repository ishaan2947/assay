"""Adding up what came of it, with no more confidence than the numbers can bear."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

import numpy as np
import polars as pl
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict

Period = Literal["development", "held-out"]

_TRIES = 4000
_SEED = 1862  # Fixed, so the same finds always give the same range.


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Stat(_Result):
    """How a group of finds did over one holding period, after costs. Shares, not percentages."""

    days: int
    count: int
    stock: float | None = None
    market: float | None = None
    edge: float | None = None  # The average of stock minus market.
    low: float | None = None  # Luck alone could have moved that average between here...
    high: float | None = None  # ...and here, nine times in ten.
    middle: float | None = None  # The median find's edge.
    beat: float | None = None  # The share of finds that beat the market.


class Group(_Result):
    name: str
    stats: tuple[Stat, ...]


class Find(_Result):
    """One strike and everything that came of it."""

    day: date
    ticker: str
    cik: int
    name: str
    grade: float
    layers: dict[str, float]
    alerted: bool  # Whether the limits on emails would have let it through.
    bought: date | None
    results: dict[int, tuple[float, float]]  # Days held: the stock's change after costs, SPY's.
    stopped: tuple[int, ...] = ()  # Holding periods it did not live to see.


class Results(_Result):
    """One period of the replay. This is the file the website and the README are written from."""

    period: Period
    config: str
    first: date
    last: date
    prices_to: date
    weeks: int
    cost_bps_per_side: float
    companies: int
    drilled_a_week: float
    linked: float  # Share of all dollars traded that could be tied to a company.
    turned_away: dict[str, float]  # A week, by reason.
    finalists: int
    rejected: dict[str, int]  # Finalists by what became of them.
    groups: tuple[Group, ...]
    bands: tuple[Group, ...]
    strikes: tuple[Find, ...]
    known: dict[str, float]  # Share of drilled stocks with a figure for each piece of evidence.
    benchmark: dict[int, float]  # SPY's price change each calendar year, as a check on the tape.

    @classmethod
    def load(cls, path: Path) -> Results:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=1) + "\n", encoding="utf-8", newline="\n")

    def group(self, name: str) -> Group:
        return next(group for group in self.groups if group.name == name)


def after_costs(change: Any, cost_bps_per_side: float) -> Any:
    """A price change once the cost of buying and of selling has come out of it."""
    keep = 1 - cost_bps_per_side / 10_000
    return (1 + change) * keep * keep - 1


def luck(
    values: NDArray[np.float64], months: NDArray[np.int64], span: int, days: int
) -> tuple[float, float] | None:
    """The range an average could easily have fallen in by luck, nine times in ten.

    ``months`` counts from the start of a study ``span`` months long. Finds made close together
    share their fate, so whole runs of months are redrawn rather than single finds, each a little
    longer than the holding period. With fewer than four such runs there is no telling.
    """
    run = math.ceil(days / 30) + 1
    if span < 4 * run:
        return None
    total = np.bincount(months, weights=values, minlength=span)
    count = np.bincount(months, minlength=span)
    random = np.random.default_rng(_SEED)
    starts = random.integers(0, span, size=(_TRIES, math.ceil(span / run)))
    picks = (starts[:, :, None] + np.arange(run)).reshape(_TRIES, -1)[:, :span] % span
    sums, counts = total[picks].sum(axis=1), count[picks].sum(axis=1)
    averages = sums[counts > 0] / counts[counts > 0]
    low, high = np.percentile(averages, (5, 95))
    return float(low), float(high)


@dataclass(frozen=True, slots=True)
class Terms:
    """What every group is measured by."""

    first: date  # The first and last survey of the period, whatever was found when.
    last: date
    held: tuple[int, ...]
    cost_bps_per_side: float
    least: int  # Fewer results than this are counted but not averaged.

    @property
    def months(self) -> int:
        return (self.last.year - self.first.year) * 12 + self.last.month - self.first.month + 1


def stat(finds: pl.DataFrame, days: int, terms: Terms) -> Stat:
    """Averages for one holding period, or only a count when there are too few to average."""
    known = finds.select(
        "day", own=pl.col(f"own_{days}"), market=pl.col(f"market_{days}")
    ).drop_nulls()
    if known.height < terms.least:
        return Stat(days=days, count=known.height)
    own = after_costs(known["own"].to_numpy(), terms.cost_bps_per_side)
    market = known["market"].to_numpy()
    edge = own - market
    when, first = known["day"].dt, terms.first
    months = (
        (when.year() - first.year).cast(pl.Int64) * 12 + when.month() - first.month
    ).to_numpy()
    # Finds from the last months are too fresh to have a result, so the study ends sooner for them.
    span = min(terms.months, int(months.max()) + 1)
    range_ = luck(edge, months, span, days)
    low, high = range_ if range_ else (None, None)
    return Stat(
        days=days,
        count=known.height,
        stock=_share(own.mean()),
        market=_share(market.mean()),
        edge=_share(edge.mean()),
        low=None if low is None else _share(low),
        high=None if high is None else _share(high),
        middle=_share(np.median(edge)),
        beat=_share((edge > 0).mean()),
    )


def _share(value: Any) -> float:
    return round(float(value), 4)


def group(name: str, finds: pl.DataFrame, terms: Terms) -> Group:
    return Group(name=name, stats=tuple(stat(finds, days, terms) for days in terms.held))


def first_finds(finds: pl.DataFrame, cooldown_days: int) -> pl.DataFrame:
    """Count a company once, and again only after the cooldown that alerts have to respect."""
    last: dict[int, date] = {}
    keep = []
    ordered = finds.sort("day", "cik")
    for day, cik in ordered.select("day", "cik").iter_rows():
        fresh = cik not in last or day - last[cik] >= timedelta(days=cooldown_days)
        keep.append(fresh)
        if fresh:
            last[cik] = day
    return ordered.filter(pl.Series(keep, dtype=pl.Boolean))


def once_a_month(rows: pl.DataFrame) -> pl.DataFrame:
    """The first survey of each month. Weekly ones overlap so much that they add nothing."""
    first = rows.group_by(pl.col("day").dt.truncate("1mo").alias("month")).agg(pl.col("day").min())
    return rows.join(first.select("day"), on="day", how="semi")


#: The grade bands worth telling apart. Few stocks reach the upper ones.
BANDS = ((0, 20), (20, 30), (30, 40), (40, 50), (50, 60), (60, 101))


def bands(graded: pl.DataFrame, terms: Terms) -> tuple[Group, ...]:
    monthly = once_a_month(graded)
    return tuple(
        group(
            f"{low} to {high}" if high <= 100 else f"{low} and up",
            monthly.filter(pl.col("grade") >= low, pl.col("grade") < high),
            terms,
        )
        for low, high in BANDS
    )


def plainly(found: Stat, what: str = "strikes") -> str:
    """One sentence on whether a group beat the market, claiming no more than the numbers allow."""
    if found.edge is None:
        return (
            f"There were only {found.count} {what} to judge by, which is too few to say anything."
        )
    if found.low is None or found.high is None:
        return f"The period is too short to tell what {found.count} {what} owe to luck."
    points = f"{abs(found.edge) * 100:.1f} percentage points"
    after = f"over {found.days} days, after costs"
    if found.low > 0:
        return f"The {found.count} {what} beat SPY by {points} on average {after}."
    if found.high < 0:
        return f"The {found.count} {what} did not beat SPY. They trailed it by {points} {after}."
    side = "ahead of" if found.edge > 0 else "behind"
    return (
        f"The {found.count} {what} did not reliably beat SPY. They finished {points} {side} it "
        f"{after}, which luck alone could explain."
    )


def shares(counts: Mapping[str, int], weeks: int) -> dict[str, float]:
    return {reason: round(count / weeks, 1) for reason, count in sorted(counts.items())}
