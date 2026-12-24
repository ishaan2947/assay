"""Works past weeks the way the nightly run works today, using only what was public at the time.

Every score comes from the same functions as the live survey. What differs is where the data comes
from: here it is all from the SEC's own archives, so the study needs no key and hides no company
that has since disappeared.
"""

from __future__ import annotations

import json
import logging
import multiprocessing
import os
import zipfile
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from assay import acid, pipeline
from assay.config import LAYER_NAMES, Config, LayerName
from assay.data.edgar import Company, Filing
from assay.data.facts import REPORTS, FactBook, Fundamentals
from assay.data.http import ProviderError
from assay.data.insiders import Trade, summarise
from assay.data.sectors import sector_of
from assay.market_calendar import sessions_between
from assay.research.outcomes import Market, outcomes
from assay.research.quotes import Days, Quotes, Share, disposals, find_splits, share_counts
from assay.scoring import measure
from assay.scoring.grading import Grade, grade

log = logging.getLogger(__name__)

Evidence = tuple[LayerName, str]
#: Weighed against the sector, so only known once every company of the day has been measured.
_AMONG: tuple[Evidence, ...] = (
    ("value", "sector_ebit_yield_pct"),
    ("value", "sector_fcf_yield_pct"),
    ("dislocation", "sector_relative_fall"),
)


def survey_days(start: date, end: date) -> list[date]:
    """The last session of every week."""
    last: dict[tuple[int, int], date] = {}
    for day in sessions_between(start, end):
        last[day.isocalendar()[:2]] = day
    return sorted(last.values())


def _column(evidence: Evidence) -> str:
    return ".".join(evidence)


def _evidence(config: Config) -> list[Evidence]:
    return [(name, key) for name in LAYER_NAMES for key in config.layers[name].evidence]


@dataclass(frozen=True, slots=True)
class Job:
    """One company, the days it was worth drilling, and which of its share classes to use."""

    cik: int
    days: tuple[tuple[date, int], ...]
    shares: tuple[Quotes, ...]
    trades: pl.DataFrame


@dataclass(frozen=True, slots=True)
class Archive:
    """The SEC's bulk files, opened once by each process."""

    facts: Path
    filings: Path
    config: Config
    market: Market
    until: date  # Nothing filed after this day may be read, not even by accident.

    def book(self, cik: int) -> FactBook | None:
        payload = _member(self.facts, f"CIK{cik:010d}.json")
        if not payload:
            return None
        book = FactBook.from_json(payload)
        for tag, facts in book.facts.items():
            book.facts[tag] = [fact for fact in facts if fact.filed <= self.until]
        return book

    def company(self, cik: int) -> Company | None:
        """A company's whole filing list. The archive splits long ones over several files."""
        payload = _member(self.filings, f"CIK{cik:010d}.json")
        if not payload:
            return None
        recent = payload["filings"]["recent"]
        for page in payload["filings"].get("files", []):
            older = _member(self.filings, page["name"]) or {}
            for column in recent:
                recent[column] = [*recent[column], *older.get(column, [])]
        return Company.from_json(payload)


_open: dict[Path, zipfile.ZipFile] = {}


def _member(archive: Path, name: str) -> dict[str, Any] | None:
    if archive not in _open:
        _open[archive] = zipfile.ZipFile(archive)
    try:
        payload: dict[str, Any] = json.loads(_open[archive].read(name))
    except KeyError:
        return None
    return payload


@dataclass(slots=True)
class _File:
    """Everything known about one company, laid out by date."""

    company: Company
    timeline: list[Fundamentals]
    filed: list[date]
    shares: list[Share]

    @classmethod
    def read(cls, job: Job, archive: Archive) -> _File | None:
        book, company = archive.book(job.cik), archive.company(job.cik)
        if book is None or company is None or book.last_report is None:
            return None
        timeline = list(book.timeline())
        reports = share_counts(book, archive.until.toordinal())
        gone = disposals(company)
        shares = [
            Share(quotes, find_splits(quotes, reports), archive.market.sessions, gone)
            for quotes in (raw.without_slips() for raw in job.shares)
        ]
        return cls(company, timeline, [f.filed for f in timeline], shares)

    def known(self, day: date) -> list[Fundamentals]:
        return self.timeline[: bisect_right(self.filed, day)]


def _trades(rows: Iterable[tuple[Any, ...]], cik: int) -> list[Trade]:
    return [
        Trade(
            issuer=cik, owner=owner, owner_name="", senior=senior, side="buy" if bought else "sell",
            traded=traded, filed=filed, shares=shares, price=price, held_after=held_after,
            accession=accession, amended=amended,
        )
        for senior, filed, owner, bought, traded, shares, price, held_after, accession, amended
        in rows
    ]  # fmt: skip


def drill(job: Job, archive: Archive) -> tuple[pl.DataFrame | None, Counter[str]]:
    """Measure one company on every day it was worth drilling."""
    turned_away: Counter[str] = Counter()
    file = _File.read(job, archive)
    if file is None:
        turned_away["unreported"] += len(job.days)
        return None, turned_away
    config = archive.config
    if config.survey.excludes_sic(file.company.sic):
        turned_away["financial"] += len(job.days)
        return None, turned_away
    window = config.layers["conviction"].window_days or 90
    trades = _trades(job.trades.rows(), job.cik)
    traded = [t.traded for t in trades]
    histories = [share.history() for share in file.shares]
    seen: dict[tuple[int, int], dict[date, measure.Valuation | None]] = defaultdict(dict)
    evidence = _evidence(config)
    rows: list[dict[str, Any]] = []
    for day, which in job.days:
        start = file.shares[which].usable_from(day.toordinal())
        history = histories[which].since(date.fromordinal(start))
        known = file.known(day)
        close = history.close_on(day)
        if not known or close is None:
            turned_away["unreported"] += 1
            continue
        f = known[-1]
        drop = measure.fall(history, day, config.survey.min_price_history_sessions)
        size = pipeline.market_value(f, history, close)
        if drop is None:
            turned_away["unseasoned"] += 1
            continue
        if size is None or size < config.survey.min_market_cap_usd:
            turned_away["small"] += 1
            continue
        now = measure.valuation(f, history, day)
        past = measure.own_history(known, history, day, seen=seen[which, start])
        first, last = bisect_right(traded, day - timedelta(days=window)), bisect_right(traded, day)
        activity = summarise(trades[first:last], day, window)
        alone = measure.alone(f, now, past, drop, activity)
        rows.append(
            {
                "day": day,
                "cik": job.cik,
                "which": which,
                "sector": sector_of(file.company.sic),
                "size": size,
                "valued": now is not None,
                "ebit_yield": now.ebit_yield if now else None,
                "fcf_yield": now.fcf_yield if now else None,
                "depth": drop.depth,
                "since_low": drop.sessions_since_low,
                **{_column((name, key)): alone[name].get(key) for name, key in evidence},
                **outcomes(file.shares[which], day, archive.market, config.backtest.holding_days),
            }
        )
    if not rows:
        return None, turned_away
    return pl.DataFrame(rows, schema_overrides=_types(config)), turned_away


def _types(config: Config) -> dict[str, Any]:
    floats = ["size", "ebit_yield", "fcf_yield", "depth", *map(_column, _evidence(config))]
    held = config.backtest.holding_days
    return (
        dict.fromkeys(floats, pl.Float64)
        | {f"{who}_{days}": pl.Float64 for days in held for who in ("own", "market")}
        | {f"stopped_{days}": pl.Boolean for days in held}
        | {"day": pl.Date, "bought": pl.Date, "cik": pl.Int64}
    )


def _regrade(row: dict[str, Any], config: Config) -> Grade:
    measured: dict[LayerName, dict[str, float | None]] = defaultdict(dict)
    for name, key in _evidence(config):
        measured[name][key] = row[_column((name, key))]
    return grade(config, measured)


def compare(day: pl.DataFrame, config: Config) -> pl.DataFrame:
    """Add the measurements against each sector, then grade every company of one day."""
    rows = day.to_dicts()
    sectors: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        sectors[row["sector"]].append(row)
    for group in sectors.values():
        peers = measure.Peers(
            ebit_yields=tuple(r["ebit_yield"] for r in group),
            fcf_yields=tuple(r["fcf_yield"] for r in group),
            falls=tuple(r["depth"] for r in group),
        )
        for row in group:
            now = (
                measure.Valuation(row["size"], 0.0, row["ebit_yield"], row["fcf_yield"])
                if row["valued"]
                else None
            )
            seen = measure.among(now, measure.Fall(row["depth"], row["since_low"]), peers)
            for name, key in _AMONG:
                row[_column((name, key))] = seen[name].get(key)
            result = _regrade(row, config)
            row["grade"] = result.total
            row["strong"] = len(result.strong_layers)
            for layer in result.layers:
                row[layer.layer] = layer.score
    scores = dict.fromkeys(("grade", *LAYER_NAMES), pl.Float64)
    return pl.DataFrame(rows, schema_overrides=_types(config) | scores)


def finalists(graded: pl.DataFrame, config: Config) -> pl.DataFrame:
    """Each day's best, by the rule the nightly run uses."""
    rules = config.finalists
    return (
        graded.filter(
            pl.col("grade") >= rules.min_grade, pl.col("strong") >= rules.min_strong_layers
        )
        .sort(["day", "grade", "cik"], descending=[False, True, False])
        .group_by("day", maintain_order=True)
        .head(rules.max_per_day)
    )


@dataclass(frozen=True, slots=True)
class Trial:
    """One finalist, ready for the acid."""

    sample: acid.Sample
    grade: Grade
    current: bool  # Whether its accounts included its newest report.

    def verdict(self, read: Callable[[Filing], str], config: Config) -> Verdict:
        reactions = acid.run(replace(self.sample, read=read), config.acid)
        vetoed = any(r.verdict == "veto" for r in reactions)
        if vetoed:  # Settled already, so whatever was left unread is beside the point.
            reactions = tuple(r for r in reactions if r.verdict != "unknown")
        day, f = self.sample.day, self.sample.fundamentals
        return Verdict(vetoed, pipeline.judge(self.grade, reactions, f, self.current, day, config))


@dataclass(frozen=True, slots=True)
class Verdict:
    vetoed: bool
    reasons: tuple[str, ...]  # Why it is not a strike. Empty when it is one.


def unread(filing: Filing) -> str:
    """Stands in for a filing's text while the tests that do not need any are run."""
    raise ProviderError("replay", f"{filing.accession} has not been read yet")


def try_finalists(
    job: Job, rows: Sequence[dict[str, Any]], archive: Archive
) -> list[tuple[Trial, Verdict]]:
    """Pour every acid that needs no reading. Only what survives is worth fetching documents for."""
    file = _File.read(job, archive)
    if file is None:
        return []
    out = []
    for row in rows:
        day, which = row["day"], row["which"]
        share = file.shares[which]
        history = share.history().since(date.fromordinal(share.usable_from(day.toordinal())))
        f = file.known(day)[-1]
        now = measure.valuation(f, history, day)
        sample = acid.Sample(day, f, now, history.until(day), file.company, unread)
        newest = file.company.latest(*REPORTS, by=day)
        current = newest is None or f.filed >= newest.filed
        trial = Trial(sample, _regrade(row, archive.config), current)
        out.append((trial, trial.verdict(unread, archive.config)))
    return out


# Spreading the work over every processor

_archive: Archive | None = None


def _start(archive: Archive) -> None:
    global _archive
    _archive = archive


def _drill(job: Job) -> tuple[pl.DataFrame | None, Counter[str]]:
    if _archive is None:
        raise RuntimeError("this process was not started properly")
    return drill(job, _archive)


def _try(task: tuple[Job, list[dict[str, Any]]]) -> list[tuple[Trial, Verdict]]:
    if _archive is None:
        raise RuntimeError("this process was not started properly")
    return try_finalists(*task, _archive)


def _compare(day: pl.DataFrame) -> pl.DataFrame:
    if _archive is None:
        raise RuntimeError("this process was not started properly")
    return compare(day, _archive.config)


@dataclass(slots=True)
class Crew:
    """Runs jobs on every processor, or right here when there are only a few."""

    archive: Archive
    pool: ProcessPoolExecutor | None = None

    def __enter__(self) -> Crew:
        _start(self.archive)
        if (os.cpu_count() or 1) > 1:
            # Copying a process that polars has already started threads in can freeze the copy.
            fresh = multiprocessing.get_context("spawn")
            self.pool = ProcessPoolExecutor(
                mp_context=fresh, initializer=_start, initargs=(self.archive,)
            )
        return self

    def __exit__(self, *_: object) -> None:
        if self.pool:
            self.pool.shutdown()

    def _map[T, R](self, work: Callable[[T], R], items: Sequence[T], chunk: int) -> Iterator[R]:
        if self.pool is None or len(items) < 200:
            return map(work, items)
        return iter(self.pool.map(work, items, chunksize=chunk))

    def drill(self, jobs: Sequence[Job]) -> tuple[pl.DataFrame, Counter[str]]:
        tables, turned_away = [], Counter[str]()
        for done, (table, away) in enumerate(self._map(_drill, jobs, 4), start=1):
            turned_away += away
            if table is not None:
                tables.append(table)
            if done % 500 == 0:
                log.info("drilled %d of %d companies", done, len(jobs))
        return pl.concat(tables), turned_away

    def compare(self, drilled: pl.DataFrame) -> pl.DataFrame:
        days = drilled.partition_by("day")
        return pl.concat(self._map(_compare, days, 4))

    def try_finalists(
        self, jobs: Sequence[tuple[Job, list[dict[str, Any]]]]
    ) -> list[tuple[Trial, Verdict]]:
        return [result for results in self._map(_try, jobs, 4) for result in results]


def sessions_array(start: date, end: date) -> Days:
    return np.array([d.toordinal() for d in sessions_between(start, end)], dtype=np.int32)
