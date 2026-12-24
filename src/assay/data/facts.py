"""Point-in-time fundamentals from SEC XBRL "company facts".

Every number carries the date it was filed. Asking for a company as of some day uses only what had
been published by then, including the original figures for anything restated later. The live run and
the backtest share this code, which is what keeps hindsight out of both.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from assay.data.concepts import (
    BALANCES,
    DILUTED_SHARES,
    FLOWS,
    SHARES_OUTSTANDING,
    WANTED_TAGS,
)

_QUARTER = range(75, 121)  # Retailers use 12- and 16-week quarters.
_YEAR = range(345, 386)
_SLACK = timedelta(days=7)
_MEMORY = timedelta(days=8 * 365)  # Nothing here looks back further than five fiscal years.

#: Reports by US companies that file every quarter. Foreign companies use other forms.
REPORTS = frozenset({"10-K", "10-Q", "10-KT", "10-QT"})

Period = tuple[date, date]


@dataclass(frozen=True, slots=True)
class Fact:
    """One reported number and the day it became public."""

    start: date | None
    end: date
    value: float
    filed: date


@dataclass(frozen=True, slots=True)
class Quarter:
    end: date
    value: float


@dataclass(frozen=True, slots=True)
class Fundamentals:
    """What was publicly known about a company's finances on one day.

    ``None`` always means "not known". It is never replaced by a guess that could flatter.
    """

    filed: date
    period_end: date
    reported_on: date  # When this period's results first became public.
    revenue: float | None = None
    revenue_prior: float | None = None
    operating_income: float | None = None
    operating_income_prior: float | None = None
    net_income: float | None = None
    pretax_income: float | None = None
    income_tax: float | None = None
    operating_cash_flow: float | None = None
    capex: float | None = None
    free_cash_flow: float | None = None
    free_cash_flow_prior: float | None = None
    depreciation: float | None = None
    interest_expense: float | None = None
    one_off_gains: float | None = None
    cash: float | None = None
    short_term_investments: float | None = None
    debt_current: float | None = None
    debt: float | None = None
    equity: float | None = None
    liabilities: float | None = None
    shares: float | None = None
    shares_on: date | None = None
    diluted_shares: float | None = None
    diluted_shares_prior: float | None = None
    revenue_growth_by_quarter: tuple[float | None, ...] = ()  # Newest first, year on year.
    annual_revenue: tuple[float, ...] = ()  # Newest first.
    annual_free_cash_flow: tuple[float, ...] = ()  # Newest first.


def _without_repeats(rows: list[Fact]) -> list[Fact]:
    """Facts in filing order, leaving out later reports that merely repeat a known figure."""
    latest: dict[tuple[date | None, date], float] = {}
    out = []
    for fact in sorted(rows, key=lambda f: f.filed):
        period = (fact.start, fact.end)
        if latest.get(period) != fact.value:
            latest[period] = fact.value
            out.append(fact)
    return out


def _near(day: date, target: date) -> bool:
    return abs(day - target) <= _SLACK


def _lookup(values: Mapping[date, float], day: date) -> float | None:
    """The value dated ``day``, allowing for a few days' drift in fiscal calendars."""
    if day in values:
        return values[day]
    close = [d for d in values if _near(d, day)]
    return values[min(close, key=lambda d: abs(d - day))] if close else None


@dataclass(slots=True)
class _Tag:
    """The latest known value for each period under one tag."""

    periods: dict[Period, float] = field(default_factory=dict)
    instants: dict[date, float] = field(default_factory=dict)

    def learn(self, fact: Fact) -> None:
        if fact.start is None:
            self.instants[fact.end] = fact.value
        else:
            self.periods[fact.start, fact.end] = fact.value

    def discrete(
        self, since: date, *, additive: bool
    ) -> tuple[dict[date, tuple[date, float]], dict[date, float]]:
        """Split what was reported for periods starting after ``since`` into quarters and years.

        Cash flow statements report the year to date, so most quarters are differences between
        two cumulative figures that share a start date. That only works for amounts that add up;
        an average share count is not ``additive``, so only figures reported outright are used.
        """
        quarters: dict[date, tuple[date, float]] = {}
        years: dict[date, float] = {}
        by_start: dict[date, list[tuple[date, float]]] = {}
        periods = [(s, e, v) for (s, e), v in self.periods.items() if s >= since]
        for start, end, value in periods:
            days = (end - start).days + 1
            if days in _YEAR:
                years[end] = value
            if days <= _YEAR.stop:
                by_start.setdefault(start, []).append((end, value))
        for start, ends in by_start.items() if additive else ():
            ends.sort()
            previous_end, previous_value = start - timedelta(days=1), 0.0
            for end, value in ends:
                if (end - previous_end).days in _QUARTER:
                    quarters[end] = (previous_end + timedelta(days=1), value - previous_value)
                previous_end, previous_value = end, value
        for start, end, value in periods:
            if (end - start).days + 1 in _QUARTER:
                quarters[end] = (start, value)  # A figure reported outright beats a derived one.
        if additive:
            _derive_fourth_quarters(quarters, years)
        return quarters, years


def _derive_fourth_quarters(
    quarters: dict[date, tuple[date, float]], years: dict[date, float]
) -> None:
    """Annual reports rarely state the last quarter, so take the other three from the year."""
    for end, total in years.items():
        if end in quarters:
            continue
        cursor, running = end - timedelta(days=91), 0.0
        third_quarter_end: date | None = None
        for _ in range(3):
            match = next((q for q in quarters if abs((q - cursor).days) <= 18), None)
            if match is None:
                break
            third_quarter_end = third_quarter_end or match
            start, value = quarters[match]
            running += value
            cursor = start - timedelta(days=1)
        else:
            if third_quarter_end is not None:
                quarters[end] = (third_quarter_end + timedelta(days=1), total - running)


@dataclass(frozen=True, slots=True)
class _Flow:
    """Quarters and years for one measure, assembled from its tags in order of preference."""

    quarters: dict[date, tuple[date, float]]
    years: dict[date, float]

    @classmethod
    def build(cls, tags: Iterable[_Tag], since: date, *, additive: bool = True) -> _Flow:
        quarters: dict[date, tuple[date, float]] = {}
        years: dict[date, float] = {}
        for tag in tags:
            q, y = tag.discrete(since, additive=additive)
            for end, quarter in q.items():
                quarters.setdefault(end, quarter)
            for end, value in y.items():
                years.setdefault(end, value)
        return cls(quarters, years)

    def quarter(self, end: date) -> float | None:
        return _lookup({d: v for d, (_, v) in self.quarters.items()}, end)

    def trailing_year(self, end: date) -> float | None:
        """Twelve months to ``end``: a reported year, or four quarters that join up exactly."""
        reported = _lookup(self.years, end)
        if reported is not None:
            return reported
        total, cursor, first = 0.0, end, end
        for _ in range(4):
            match = cursor if cursor in self.quarters else None
            match = match or next((d for d in self.quarters if _near(d, cursor)), None)
            if match is None:
                return None
            first, value = self.quarters[match]
            total += value
            cursor = first - timedelta(days=1)
        return total if (end - first).days + 1 in range(340, 392) else None

    def recent_years(self, end: date, count: int) -> tuple[tuple[date, float], ...]:
        """Consecutive fiscal years, newest first, stopping at the first gap."""
        ends = sorted((d for d in self.years if d <= end + _SLACK), reverse=True)
        out: list[tuple[date, float]] = []
        previous: date | None = None
        for day in ends:
            if previous is not None and (previous - day).days not in _YEAR:
                if (previous - day).days < _YEAR.start:
                    continue
                break
            out.append((day, self.years[day]))
            previous = day
            if len(out) == count:
                break
        return tuple(out)


def _less(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else a - b


@dataclass(slots=True)
class FactBook:
    """Everything a company has reported, in the order the market learned it."""

    cik: int
    name: str
    facts: dict[str, list[Fact]]
    last_report: date | None = None  # When the newest quarterly or annual report here was filed.

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> FactBook:
        """Read the SEC's companyfacts format, keeping only the tags ASSAY uses."""
        facts: dict[str, list[Fact]] = {}
        last_report: date | None = None
        for taxonomy in ("dei", "us-gaap"):
            for tag, body in payload.get("facts", {}).get(taxonomy, {}).items():
                if tag not in WANTED_TAGS:
                    continue
                for unit, rows in body.get("units", {}).items():
                    if unit not in ("USD", "shares"):
                        continue
                    for row in rows:
                        if row.get("val") is None:
                            continue
                        filed = date.fromisoformat(row["filed"])
                        start = date.fromisoformat(row["start"]) if "start" in row else None
                        end = date.fromisoformat(row["end"])
                        facts.setdefault(tag, []).append(Fact(start, end, float(row["val"]), filed))
                        if row.get("form") in REPORTS:
                            last_report = max(last_report or filed, filed)
        return cls(
            int(payload["cik"]),
            str(payload.get("entityName", "")),
            {tag: _without_repeats(rows) for tag, rows in facts.items()},
            last_report,
        )

    def to_compact(self) -> dict[str, Any]:
        """A small form for the local cache."""
        return {
            "cik": self.cik,
            "name": self.name,
            "last_report": self.last_report.isoformat() if self.last_report else None,
            "facts": {
                tag: [
                    [f.start.isoformat() if f.start else None, f.end.isoformat(), f.value,
                     f.filed.isoformat()]
                    for f in rows
                ]
                for tag, rows in self.facts.items()
            },
        }  # fmt: skip

    @classmethod
    def from_compact(cls, payload: Mapping[str, Any]) -> FactBook:
        day = date.fromisoformat
        return cls(
            payload["cik"],
            payload["name"],
            {
                tag: [Fact(day(s) if s else None, day(e), v, day(f)) for s, e, v, f in rows]
                for tag, rows in payload["facts"].items()
            },
            day(payload["last_report"]) if payload["last_report"] else None,
        )

    def timeline(
        self, until: date | None = None, since: date | None = None
    ) -> Iterator[Fundamentals]:
        """The company as it looked after each filing, oldest first.

        With ``since``, the first view is the one that was current on that day.
        """
        queue = sorted(
            ((fact.filed, tag, fact) for tag, rows in self.facts.items() for fact in rows),
            key=lambda item: item[0],
        )
        known: dict[str, _Tag] = {}
        shares: tuple[date, float] | None = None
        first_seen: dict[date, date] = {}
        i = 0
        while i < len(queue):
            day = queue[i][0]
            if until is not None and day > until:
                return
            while i < len(queue) and queue[i][0] == day:
                _, tag, fact = queue[i]
                known.setdefault(tag, _Tag()).learn(fact)
                i += 1
            if since is not None and i < len(queue) and queue[i][0] <= since:
                continue
            shares = self._shares(known) or shares
            view = _summarise(known, day, shares, first_seen)
            if view is not None:
                yield view

    def as_of(self, day: date) -> Fundamentals | None:
        """The most recent view available on ``day``."""
        view = None
        for view in self.timeline(until=day):  # noqa: B007 - only the last one matters
            pass
        return view

    @staticmethod
    def _shares(known: Mapping[str, _Tag]) -> tuple[date, float] | None:
        for tag in SHARES_OUTSTANDING:
            instants = known[tag].instants if tag in known else {}
            if instants:
                latest = max(instants)
                if instants[latest] > 0:
                    return latest, instants[latest]
        return None


def _summarise(
    known: Mapping[str, _Tag],
    filed: date,
    shares: tuple[date, float] | None,
    first_seen: dict[date, date],
) -> Fundamentals | None:
    newest = max(
        (end for tag in FLOWS["revenue"] if tag in known for _, end in known[tag].periods),
        default=None,
    )
    if newest is None:
        return None
    since = newest - _MEMORY

    def flow(tags: tuple[str, ...], *, additive: bool = True) -> _Flow:
        return _Flow.build((known[tag] for tag in tags if tag in known), since, additive=additive)

    revenue = flow(FLOWS["revenue"])
    ends = {*revenue.quarters, *revenue.years}
    if not ends:
        return None
    end = max(ends)
    a_year_ago = end - timedelta(days=364)

    def balance(name: str) -> float | None:
        for tag in BALANCES[name]:
            if tag in known:
                value = _lookup(known[tag].instants, end)
                if value is not None:
                    return value
        return None

    flows = {name: flow(tags) for name, tags in FLOWS.items() if name != "revenue"}
    year = {name: series.trailing_year(end) for name, series in flows.items()}
    cash_flow, capex = flows["operating_cash_flow"], flows["capex"]
    prior_cash_flow = cash_flow.trailing_year(a_year_ago)
    fcf_years: list[float] = []
    for year_end, generated in cash_flow.recent_years(end, 5):
        spent = _lookup(capex.years, year_end)
        if spent is None:
            break
        fcf_years.append(generated - spent)

    growth: list[float | None] = []
    for back in range(5):
        when = end - timedelta(days=round(91.25 * back))
        now, then = revenue.quarter(when), revenue.quarter(when - timedelta(days=364))
        growth.append(now / then - 1 if now is not None and then is not None and then > 0 else None)

    debt_due = balance("debt_due")
    if debt_due is None:
        parts = [balance("debt_due_long_term"), balance("debt_due_short_term")]
        reported = [part for part in parts if part is not None]
        debt_due = sum(reported) if reported else None

    diluted = flow(DILUTED_SHARES, additive=False)
    return Fundamentals(
        filed=filed,
        period_end=end,
        reported_on=first_seen.setdefault(end, filed),
        revenue=revenue.trailing_year(end),
        revenue_prior=revenue.trailing_year(a_year_ago),
        operating_income=year["operating_income"],
        operating_income_prior=flows["operating_income"].trailing_year(a_year_ago),
        net_income=year["net_income"],
        pretax_income=year["pretax_income"],
        income_tax=year["income_tax"],
        operating_cash_flow=year["operating_cash_flow"],
        capex=year["capex"],
        free_cash_flow=_less(year["operating_cash_flow"], year["capex"]),
        free_cash_flow_prior=_less(prior_cash_flow, capex.trailing_year(a_year_ago)),
        depreciation=year["depreciation"],
        interest_expense=year["interest_expense"],
        one_off_gains=year["one_off_gains"],
        cash=balance("cash"),
        short_term_investments=balance("short_term_investments"),
        debt_current=debt_due,
        debt=_total_debt(balance("debt_total"), debt_due, balance("debt_later")),
        equity=balance("equity"),
        liabilities=balance("liabilities"),
        shares=shares[1] if shares else None,
        shares_on=shares[0] if shares else None,
        diluted_shares=_share_average(diluted, end),
        diluted_shares_prior=_share_average(diluted, a_year_ago),
        revenue_growth_by_quarter=tuple(growth),
        annual_revenue=tuple(value for _, value in revenue.recent_years(end, 5)),
        annual_free_cash_flow=tuple(fcf_years),
    )


def _total_debt(total: float | None, due: float | None, later: float | None) -> float | None:
    """Total debt, but only when every part of it was reported.

    One half on its own would understate what is owed, so it counts as unknown.
    """
    parts = due + later if due is not None and later is not None else None
    candidates = [x for x in (total, parts) if x is not None]
    return max(candidates) if candidates else None


def _share_average(series: _Flow, end: date) -> float | None:
    """Average diluted shares for the quarter ending ``end``, or for the year if that is all."""
    quarter = series.quarter(end)
    return quarter if quarter is not None else _lookup(series.years, end)
