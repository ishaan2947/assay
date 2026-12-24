from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from assay.config import LAYER_NAMES, load
from assay.data.facts import FactBook, Fundamentals
from assay.data.insiders import InsiderActivity
from assay.data.prices import PriceHistory
from assay.scoring import measure
from assay.scoring.grading import grade
from tests.fixtures.filer import steady_grower

CFG = load()
DAY = date(2023, 12, 1)
TIMELINE = list(FactBook.from_json(steady_grower().payload()).timeline(until=DAY))
NOW = TIMELINE[-1]


def prices(*levels: float, end: date = DAY, every: int = 1) -> PriceHistory:
    """A price path through ``levels``, evenly spaced, one point every ``every`` days."""
    points = 5 * 365 // every
    path = []
    for i in range(points):
        at = i / (points - 1) * (len(levels) - 1)
        low = min(int(at), len(levels) - 2)
        path.append(levels[low] + (levels[low + 1] - levels[low]) * (at - low))
    days = [end - timedelta(days=every * (points - 1 - i)) for i in range(points)]
    return PriceHistory.build(days, path)


HISTORY = prices(60, 100, 50)
PAST = measure.own_history(TIMELINE, HISTORY, DAY)
DROP = measure.fall(HISTORY, DAY, 200)


def assess(
    f: Fundamentals,
    past: list[measure.Valuation | None],
    now: measure.Valuation | None,
    drop: measure.Fall | None,
    peers: measure.Peers,
    activity: InsiderActivity | None = None,
) -> Any:
    return grade(CFG, measure.everything(f, now, past, drop, activity, peers))


OPTIONAL = [
    f.name
    for f in dataclasses.fields(Fundamentals)
    if f.name not in ("filed", "period_end", "reported_on", "shares_on")
    and not f.name.startswith("annual")
    and f.name != "revenue_growth_by_quarter"
]


@settings(max_examples=150, deadline=None)
@given(st.data())
def test_forgetting_any_fundamental_never_raises_any_layer(data: st.DataObject) -> None:
    """The central promise, checked on raw fundamentals rather than on finished measurements."""

    def money(low: float, high: float) -> float:
        return data.draw(st.floats(low, high))

    debt = money(0, 5e9)
    f = dataclasses.replace(
        NOW,
        operating_income=money(-1e9, 3e9),
        net_income=money(-1e9, 3e9),
        pretax_income=money(-1e9, 3e9),
        income_tax=money(-2e8, 1.6e9),
        operating_cash_flow=money(-1e9, 3e9),
        free_cash_flow=money(-1e9, 3e9),
        depreciation=money(0, 1e9),
        cash=money(0, 5e9),
        short_term_investments=money(0, 5e9),
        debt=debt,
        liabilities=debt + money(0, 5e9),
        equity=money(-2e9, 8e9),
    )
    peers = measure.Peers(
        ebit_yields=tuple(data.draw(st.lists(st.floats(-0.1, 0.3), min_size=15, max_size=15))),
        fcf_yields=tuple(data.draw(st.lists(st.floats(-0.1, 0.3), min_size=15, max_size=15))),
        falls=tuple(data.draw(st.lists(st.floats(0, 0.8), min_size=15, max_size=15))),
    )
    forgotten = data.draw(st.sets(st.sampled_from(OPTIONAL), min_size=1))
    unknown: dict[str, Any] = dict.fromkeys(forgotten)
    poorer = dataclasses.replace(f, **unknown)

    whole = assess(f, PAST, measure.valuation(f, HISTORY, DAY), DROP, peers)
    partial = assess(poorer, PAST, measure.valuation(poorer, HISTORY, DAY), DROP, peers)
    for name in LAYER_NAMES:
        assert partial[name].score <= whole[name].score, (name, forgotten)
    assert partial.total <= whole.total


@pytest.mark.parametrize("equity", [0.0, -5e9])
def test_unreported_debt_cannot_conjure_a_return_on_no_capital(equity: float) -> None:
    """Found by the test above. Guessing at the debt made nothing look like a small something."""
    owes_nothing = dataclasses.replace(NOW, equity=equity, debt=0.0, liabilities=6e9)
    unreported = dataclasses.replace(owes_nothing, debt=None)
    assert measure.quality(owes_nothing)["roic"] is None
    assert measure.quality(unreported)["roic"] is None
    assert measure.quality(dataclasses.replace(NOW, debt=None))["roic"] is not None


@settings(max_examples=60, deadline=None)
@given(st.data())
def test_gaps_in_history_or_peers_never_raise_any_layer(data: st.DataObject) -> None:
    now = measure.valuation(NOW, HISTORY, DAY)
    yields = [data.draw(st.floats(-0.05, 0.3)) for _ in range(20)]
    falls = [data.draw(st.floats(0, 0.7)) for _ in range(20)]
    peers = measure.Peers(tuple(yields), tuple(reversed(yields)), tuple(falls))
    lost = data.draw(st.sets(st.integers(0, 19)))
    months = data.draw(st.sets(st.integers(0, len(PAST) - 1)))

    def gaps(values: tuple[float | None, ...]) -> tuple[float | None, ...]:
        return tuple(None if i in lost else v for i, v in enumerate(values))

    thinner = measure.Peers(gaps(peers.ebit_yields), gaps(peers.fcf_yields), gaps(peers.falls))
    patchy = [None if i in months else v for i, v in enumerate(PAST)]
    whole = assess(NOW, PAST, now, DROP, peers)
    partial = assess(NOW, patchy, now, DROP, thinner)
    for name in LAYER_NAMES:
        assert partial[name].score <= whole[name].score


def test_quality_of_a_sound_business() -> None:
    q = measure.quality(NOW)
    assert q["operating_margin"] == pytest.approx(0.20)
    assert q["fcf_margin"] == pytest.approx(0.17)
    assert q["cash_conversion"] == pytest.approx(0.21 / 0.15)
    assert q["net_debt_to_ebitda"] == 0  # It holds more cash than debt.
    assert q["fcf_years_positive"] == 5
    assert NOW.operating_income is not None
    assert NOW.equity is not None
    tax_rate = 0.04 / 0.19
    invested = NOW.equity + 650e6
    assert q["roic"] == pytest.approx(NOW.operating_income * (1 - tax_rate) / invested)


def test_unreported_debt_is_assumed_to_be_every_liability() -> None:
    silent = dataclasses.replace(NOW, debt=None)
    assert measure.debt_ceiling(silent) == 1_500e6
    leverage = measure.quality(silent)["net_debt_to_ebitda"]
    assert leverage is not None
    assert leverage > 0


def test_a_loss_maker_earns_nothing_for_its_earnings() -> None:
    losing = dataclasses.replace(NOW, operating_income=-1e8, net_income=-1e8, free_cash_flow=-1e8)
    now = measure.valuation(losing, prices(50, 50), DAY)
    scores = assess(losing, [], now, None, measure.Peers())
    assert scores["value"].score == 0
    q = {f.name: f.earned for f in scores["quality"].findings}
    assert (q["roic"], q["operating_margin"], q["cash_conversion"]) == (0, 0, 0)


def test_dislocation_needs_the_business_to_have_held_up() -> None:
    history = prices(100, 100, 100, 100, 100, 52)
    drop = measure.fall(history, DAY, 200)
    assert drop is not None
    assert drop.depth == pytest.approx(0.48, abs=0.01)
    steady = measure.dislocation(NOW, drop)["price_vs_business_gap"]
    assert steady == pytest.approx(0.48, abs=0.01)

    assert NOW.revenue is not None
    shrinking = dataclasses.replace(NOW, revenue_prior=NOW.revenue * 2)
    gap = measure.dislocation(shrinking, drop)["price_vs_business_gap"]
    assert gap is not None
    assert gap < 0

    unknown = dataclasses.replace(NOW, free_cash_flow_prior=None)
    gap = measure.dislocation(unknown, drop)["price_vs_business_gap"]
    assert gap is not None
    assert gap < 0


def test_a_stock_that_got_cheaper_ranks_cheap_against_its_own_past() -> None:
    cheap, dear = prices(100, 100, 40), prices(40, 40, 100)
    results = []
    for history in (cheap, dear):
        past = measure.own_history(TIMELINE, history, DAY)
        now = measure.valuation(NOW, history, DAY)
        results.append(measure.value(now, past))
    assert results[0]["own_ev_ebit_pct"] is not None
    assert results[1]["own_ev_ebit_pct"] is not None
    assert results[0]["own_ev_ebit_pct"] < 10
    assert results[1]["own_ev_ebit_pct"] > 80


def test_history_uses_only_what_was_known_each_month() -> None:
    history = prices(50, 50)
    past = measure.own_history(TIMELINE, history, DAY)
    assert past[0] is not None
    earlier = past[24]
    assert earlier is not None
    then = DAY - timedelta(days=round(30.4375 * 24))
    known = [f for f in TIMELINE if f.filed <= then][-1]
    assert earlier == measure.valuation(known, history, then)


def test_remembering_valuations_changes_nothing_but_the_speed() -> None:
    seen: dict[date, measure.Valuation | None] = {}
    for ago in (0, 7, 14, 400, 7):
        day = DAY - timedelta(days=ago)
        known = [f for f in TIMELINE if f.filed <= day]
        fresh = measure.own_history(known, HISTORY, day)
        assert measure.own_history(known, HISTORY, day, seen=seen) == fresh


def test_priced_below_its_cash_is_the_cheapest_reading_not_a_missing_one() -> None:
    rich = dataclasses.replace(NOW, cash=1e12)
    seen = measure.valuation(rich, HISTORY, DAY)
    assert seen is not None
    assert seen.enterprise_value < 0
    assert seen.ebit_yield == 1.0


def test_too_few_peers_means_no_ranking() -> None:
    assert measure.rank_among(0.2, [0.1] * (measure.MIN_PEERS - 1)) is None
    assert measure.rank_among(0.2, [0.1] * measure.MIN_PEERS) == 100
    assert measure.rank_among(0.2, [0.1] * 6 + [None] * 6) == 50


def test_conviction() -> None:
    cluster = InsiderActivity(4, 1, 3_200_000, 0, 0.3, ("a",))
    lone_seller = InsiderActivity(0, 0, 0, 5e6, None, ())
    empty = measure.Peers()
    assert assess(NOW, [], None, None, empty, cluster)["conviction"].score == 100
    assert assess(NOW, [], None, None, empty, lone_seller)["conviction"].score == 0
    assert assess(NOW, [], None, None, empty, None)["conviction"].coverage == 0


def test_climbing_out_of_a_loss_is_not_growth() -> None:
    recovering = dataclasses.replace(NOW, operating_income_prior=-5e8)
    assert measure.momentum(recovering)["operating_income_growth"] is None


def test_a_share_count_that_covers_one_class_only_is_not_believed() -> None:
    assert NOW.shares is not None
    history = prices(50, 50)
    whole = measure.valuation(NOW, history, DAY)
    assert whole is not None
    one_class = dataclasses.replace(NOW, shares=NOW.shares * 0.4)
    assert measure.valuation(one_class, history, DAY) is None
    more = dataclasses.replace(NOW, shares=NOW.shares * 2)
    assert measure.valuation(more, history, DAY).market_value == pytest.approx(  # type: ignore[union-attr]
        50 * NOW.shares * 2
    )


@pytest.mark.parametrize(
    ("last_day_before", "counted", "averaged"),
    [
        pytest.param("period_end", 2, 2, id="before the cover page count"),
        pytest.param("shares_on", 1, 2, id="between that count and the release"),
        pytest.param("reported_on", 1, 1, id="after the release"),
    ],
)
def test_a_split_is_allowed_for_exactly_once(
    last_day_before: str, counted: int, averaged: int
) -> None:
    """A 2-for-1 split doubles the cover page count only once it has happened. The average is
    doubled by the accounts themselves for any split up to the day they are released."""
    assert NOW.shares is not None
    assert NOW.shares_on is not None
    assert NOW.diluted_shares is not None
    assert NOW.period_end < NOW.shares_on < NOW.reported_on < DAY
    eve: date = getattr(NOW, last_day_before)
    days = [NOW.period_end - timedelta(days=9), eve, eve + timedelta(days=1), DAY]
    history = PriceHistory.build(days, [50, 50, 50, 50], [2, 2, 1, 1])
    split = dataclasses.replace(
        NOW, shares=NOW.shares * counted, diluted_shares=NOW.diluted_shares * averaged
    )
    now = measure.valuation(split, history, DAY)
    assert now is not None
    assert now.market_value == pytest.approx(50 * NOW.diluted_shares * 2)


def test_accounts_that_forget_a_split_do_not_look_like_a_missing_share_class() -> None:
    assert NOW.shares is not None
    days = [NOW.period_end, NOW.period_end + timedelta(days=1), DAY]
    history = PriceHistory.build(days, [50, 50, 50], [2, 1, 1])
    now = measure.valuation(dataclasses.replace(NOW, shares=NOW.shares * 2), history, DAY)
    assert now is not None
    assert now.market_value == pytest.approx(50 * NOW.shares * 2)
