"""The measurements behind each layer.

Every function returns exactly the names listed in ``config/assay.toml``. A value of ``None`` means
it could not be measured. Where a figure is missing but a safe worst case is known, the worst case
is used, because that can only make a stock look worse than it is.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from assay.config import LayerName
from assay.data.facts import Fundamentals
from assay.data.insiders import InsiderActivity
from assay.data.prices import PriceHistory

Measured = dict[str, float | None]

MIN_PEERS = 12
MIN_HISTORY_MONTHS = 36
_WORST_TAX_RATE = 0.5
_FEDERAL_TAX_RATE = 0.21  # For a company that made no taxable profit.
_MIN_SHARE_AGREEMENT = 0.8


def _ratio(top: float | None, bottom: float | None) -> float | None:
    """``top / bottom`` when the bottom is positive, which it must be to mean anything here."""
    return top / bottom if top is not None and bottom is not None and bottom > 0 else None


def liquid_funds(f: Fundamentals) -> float | None:
    """Cash and short-term investments. Unreported investments count as none."""
    return None if f.cash is None else f.cash + (f.short_term_investments or 0.0)


def debt_ceiling(f: Fundamentals) -> float | None:
    """Total debt or, if it was not reported, every liability the company has."""
    return f.debt if f.debt is not None else f.liabilities


def quality(f: Fundamentals) -> Measured:
    operating_income, pretax, tax = f.operating_income, f.pretax_income, f.income_tax
    if pretax is None or tax is None:
        rate = _WORST_TAX_RATE
    elif pretax > 0:
        rate = min(_WORST_TAX_RATE, max(0.0, tax / pretax))
    else:
        rate = _FEDERAL_TAX_RATE
    debt, funds = debt_ceiling(f), liquid_funds(f)

    roic = None
    # With no equity either, the capital could be nothing at all, and then no worst case is safe.
    guessable = f.debt is not None or (f.equity is not None and f.equity > 0)
    if operating_income is not None and f.equity is not None and debt is not None and guessable:
        # Spare cash is left in the denominator, so a cash pile cannot flatter the return.
        invested = f.equity + debt
        roic = operating_income * (1 - rate) / invested if invested > 0 else None

    leverage = None
    if debt is not None and funds is not None and operating_income is not None:
        ebitda = operating_income + (f.depreciation or 0.0)
        net_debt = debt - funds
        if net_debt <= 0:
            leverage = 0.0
        elif ebitda > 0:
            leverage = net_debt / ebitda

    years = f.annual_free_cash_flow
    return {
        "roic": roic,
        "fcf_margin": _ratio(f.free_cash_flow, f.revenue),
        # Years that were not reported count as years without positive cash flow.
        "fcf_years_positive": float(sum(x > 0 for x in years[:5])) if years else None,
        "operating_margin": _ratio(operating_income, f.revenue),
        "cash_conversion": _ratio(f.operating_cash_flow, f.net_income),
        "net_debt_to_ebitda": leverage,
    }


@dataclass(frozen=True, slots=True)
class Valuation:
    """What the market was asking for the business on one day."""

    market_value: float
    enterprise_value: float
    ebit_yield: float | None
    fcf_yield: float | None


def _earnings_yield(operating_income: float | None, enterprise_value: float) -> float | None:
    """Operating income over enterprise value, kept between 0 and 1.

    Losses count as no yield at all, and a company priced below its own cash counts as fully cheap.
    Without those two limits, *not* knowing how much cash a company holds could improve its rank.
    The acid test then rejects anything priced below its cash, which is a warning, not a bargain.
    """
    if operating_income is None:
        return None
    if operating_income <= 0:
        return 0.0
    if enterprise_value <= operating_income:
        return 1.0
    return operating_income / enterprise_value


def share_count(f: Fundamentals, history: PriceHistory) -> float | None:
    """Shares in issue, in today's units, but only when two separate reports of it agree.

    Companies with several share classes sometimes report just one of them, which would make the
    whole company look absurdly cheap. The average used for earnings per share covers every class,
    so a count well below it is not believed. When both hold up, the larger is used.

    Accounts restate the average for any split up to the day they are released, whichever period
    they describe, so only splits after that day are still to be allowed for.
    """
    if f.shares is None or f.shares_on is None or f.diluted_shares is None:
        return None
    issued = f.shares * history.factor_on(f.shares_on)
    average = f.diluted_shares * history.factor_on(f.reported_on)
    return max(issued, average) if issued >= _MIN_SHARE_AGREEMENT * average > 0 else None


def valuation(f: Fundamentals, history: PriceHistory, day: date) -> Valuation | None:
    close, shares, debt = history.close_on(day), share_count(f, history), debt_ceiling(f)
    if close is None or shares is None or debt is None:
        return None
    market_value = close * shares
    enterprise_value = market_value + debt - (liquid_funds(f) or 0.0)
    if market_value <= 0:
        return None
    return Valuation(
        market_value=market_value,
        enterprise_value=enterprise_value,
        ebit_yield=_earnings_yield(f.operating_income, enterprise_value),
        fcf_yield=_ratio(f.free_cash_flow, market_value),
    )


def month_ends(day: date, months: int) -> list[date]:
    """``day`` and the same point in each earlier month, newest first."""
    return [day - timedelta(days=round(30.4375 * i)) for i in range(months)]


def own_history(
    timeline: Sequence[Fundamentals],
    history: PriceHistory,
    day: date,
    months: int = 60,
    seen: dict[date, Valuation | None] | None = None,
) -> list[Valuation | None]:
    """The stock's valuation at each month end, using only what was known at the time.

    Months that cannot be valued stay in the list as ``None``. A valuation depends on nothing but
    its own date, so a caller asking about many days can pass ``seen`` to work each out just once.
    """
    seen = {} if seen is None else seen
    i = len(timeline) - 1
    dates = month_ends(day, months)
    for when in dates:
        while i >= 0 and timeline[i].filed > when:
            i -= 1
        if when not in seen:
            seen[when] = valuation(timeline[i], history, when) if i >= 0 else None
    return [seen[when] for when in dates]


def rank_among(value: float | None, peers: Sequence[float | None]) -> float | None:
    """Percentage of ``peers`` that ``value`` beats, where higher is better.

    A peer whose figure is unknown is assumed to be better. That way a gap in somebody else's data
    can never lift this stock's score.
    """
    if value is None or not math.isfinite(value) or len(peers) < MIN_PEERS:
        return None
    beaten = sum(1 for p in peers if p is not None and math.isfinite(p) and p < value)
    return 100.0 * beaten / len(peers)


def _rank_in_past(value: float | None, past: Sequence[float | None]) -> float | None:
    """Percentage of its own earlier readings that ``value`` beats, where higher is cheaper.

    Months without a reading count as cheaper ones, so a patchy record cannot help.
    """
    known = [p for p in past if p is not None]
    if value is None or len(known) < MIN_HISTORY_MONTHS:
        return None
    return 100.0 * sum(1 for p in known if p < value) / len(past)


@dataclass(frozen=True, slots=True)
class Peers:
    """The rest of a stock's sector. ``None`` marks a peer that could not be measured."""

    ebit_yields: tuple[float | None, ...] = ()
    fcf_yields: tuple[float | None, ...] = ()
    falls: tuple[float | None, ...] = ()

    @property
    def median_fall(self) -> float | None:
        """The typical fall in the sector, treating unmeasured peers as having fallen hard.

        That raises the bar for calling this stock's own fall unusual.
        """
        if len(self.falls) < MIN_PEERS:
            return None
        return statistics.median(1.0 if f is None else f for f in self.falls)


def value(now: Valuation | None, past: Sequence[Valuation | None]) -> Measured:
    if now is None:
        return {}
    ebit_rank = _rank_in_past(now.ebit_yield, [v.ebit_yield if v else None for v in past])
    return {
        # Expressed as the multiple, where a low percentile is cheap.
        "own_ev_ebit_pct": None if ebit_rank is None else 100.0 - ebit_rank,
        "own_fcf_yield_pct": _rank_in_past(
            now.fcf_yield, [v.fcf_yield if v else None for v in past]
        ),
        "fcf_yield": now.fcf_yield,
    }


@dataclass(frozen=True, slots=True)
class Fall:
    """How far a stock is below its 52-week high, and how long since its low."""

    depth: float
    sessions_since_low: int


def fall(history: PriceHistory, day: date, min_sessions: int) -> Fall | None:
    year = history.until(day).since(day - timedelta(days=365))
    if len(year) < min_sessions or year.last_day is None or (day - year.last_day).days > 7:
        return None
    closes = year.intact
    high = float(closes.max())
    since_low = len(closes) - 1 - int(np.flatnonzero(closes == closes.min())[-1])
    return Fall(depth=1 - float(closes[-1]) / high, sessions_since_low=since_low)


def business_decline(f: Fundamentals) -> float:
    """The worst year-on-year fall in revenue, operating income or free cash flow, from 0 to 1.

    Anything that cannot be compared counts as a total loss, so an unexplained price fall is never
    mistaken for an unjustified one.
    """
    pairs = (
        (f.revenue, f.revenue_prior),
        (f.operating_income, f.operating_income_prior),
        (f.free_cash_flow, f.free_cash_flow_prior),
    )
    worst = 0.0
    for now, before in pairs:
        if now is None or before is None or before <= 0:
            return 1.0
        worst = max(worst, 1 - now / before)
    return min(1.0, worst)


def dislocation(f: Fundamentals, drop: Fall | None) -> Measured:
    if drop is None:
        return {}
    return {
        "price_vs_business_gap": drop.depth - business_decline(f),
        "sessions_since_low": float(drop.sessions_since_low),
    }


def conviction(activity: InsiderActivity | None) -> Measured:
    if activity is None:
        return {}
    traded = activity.bought + activity.sold
    return {
        "distinct_buyers": float(activity.buyers),
        "dollars_bought_log10": math.log10(activity.bought) if activity.bought >= 1 else 0.0,
        "senior_buyers": float(activity.senior_buyers),
        "median_stake_increase": activity.median_stake_increase,
        "buy_share_of_flow": activity.bought / traded if traded > 0 else 0.0,
    }


def momentum(f: Fundamentals) -> Measured:
    growth = f.revenue_growth_by_quarter
    latest = growth[0] if growth else None
    before = growth[1] if len(growth) > 1 else None
    margin, margin_prior = (
        _ratio(f.operating_income, f.revenue),
        _ratio(f.operating_income_prior, f.revenue_prior),
    )
    income_growth = None
    if f.operating_income is not None and f.operating_income_prior is not None:
        # Climbing out of a loss is measured from zero, not from a flattering negative base.
        base = f.operating_income_prior
        income_growth = f.operating_income / base - 1 if base > 0 else None
    return {
        "revenue_growth": latest,
        "revenue_acceleration": None if latest is None or before is None else latest - before,
        "operating_margin_change": (
            None if margin is None or margin_prior is None else margin - margin_prior
        ),
        "operating_income_growth": income_growth,
        # A quarter that cannot be compared counts as one that did not grow.
        "quarters_growing": (
            float(sum(g is not None and g > 0 for g in growth[:4])) if growth else None
        ),
    }


Layers = Mapping[LayerName, Measured]


def alone(
    f: Fundamentals,
    now: Valuation | None,
    past: Sequence[Valuation | None],
    drop: Fall | None,
    activity: InsiderActivity | None,
) -> Layers:
    """Everything that can be measured without looking at another company."""
    return {
        "quality": quality(f),
        "value": value(now, past),
        "dislocation": dislocation(f, drop),
        "conviction": conviction(activity),
        "momentum": momentum(f),
    }


def among(now: Valuation | None, drop: Fall | None, peers: Peers) -> Layers:
    """The three measurements that compare a stock with the rest of its sector."""
    typical = peers.median_fall
    return {
        "value": {}
        if now is None
        else {
            "sector_ebit_yield_pct": rank_among(now.ebit_yield, peers.ebit_yields),
            "sector_fcf_yield_pct": rank_among(now.fcf_yield, peers.fcf_yields),
        },
        "dislocation": {}
        if drop is None
        else {"sector_relative_fall": None if typical is None else drop.depth - typical},
    }


def together(first: Layers, second: Layers) -> Layers:
    return {layer: {**measured, **second.get(layer, {})} for layer, measured in first.items()}


def everything(
    f: Fundamentals,
    now: Valuation | None,
    past: Sequence[Valuation | None],
    drop: Fall | None,
    activity: InsiderActivity | None,
    peers: Peers,
) -> Layers:
    """All five layers at once."""
    return together(alone(f, now, past, drop, activity), among(now, drop, peers))
