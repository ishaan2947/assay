from __future__ import annotations

from datetime import date, timedelta

import pytest

from assay.data.insiders import Trade, is_senior, parse_form4, summarise
from tests.fixtures.form4 import form4

FILED = date(2026, 3, 4)
DAY = date(2026, 3, 10)


def read(**changes: object) -> list[Trade]:
    return parse_form4(form4(**changes), FILED, "0000000001-26-000001")  # type: ignore[arg-type]


def test_a_purchase_is_read_in_full() -> None:
    (trade,) = read()
    assert (trade.issuer, trade.owner, trade.side) == (1, 501, "buy")
    assert trade.senior
    assert trade.dollars == pytest.approx(412_500)
    assert trade.held_after == 60_000
    assert Trade.from_json(trade.to_json()) == trade


@pytest.mark.parametrize("code", ["A", "M", "G", "F", "X", "D"])
def test_awards_gifts_and_exercises_are_ignored(code: str) -> None:
    assert read(code=code) == []


def test_planned_purchases_are_ignored_but_planned_sales_still_count() -> None:
    assert read(planned=True) == []
    assert read(code="S", planned=True)[0].side == "sell"


def test_trades_without_a_price_are_ignored() -> None:
    assert read(price=0) == []


def test_other_forms_are_ignored() -> None:
    assert read(document_type="3") == []


def test_entity_declarations_are_refused() -> None:
    attack = form4().replace(b'<?xml version="1.0"?>', b'<!DOCTYPE x [<!ENTITY a "b">]>')
    with pytest.raises(ValueError, match="document type"):
        parse_form4(attack, FILED, "x")


@pytest.mark.parametrize(
    ("title", "senior"),
    [
        ("Chief Executive Officer", True),
        ("President and CEO", True),
        ("EVP, CFO", True),
        ("Chairman of the Board", True),
        ("Executive Vice President", False),
        ("Vice Chairman", False),
        ("President, Regional Banking Division", False),
        ("General Counsel", False),
        ("", False),
    ],
)
def test_seniority(title: str, senior: bool) -> None:
    assert is_senior(title) is senior


def test_a_cluster_counts_people_not_trades() -> None:
    trades = [
        *read(owner=501),
        *read(owner=501, traded=date(2026, 3, 3)),
        *read(owner=502, title="General Counsel", shares=2_000, held_after=4_000),
        *read(owner=503, code="S", shares=1_000),
    ]
    seen = summarise(trades, DAY, 90)
    assert (seen.buyers, seen.senior_buyers) == (2, 1)
    assert seen.bought == pytest.approx(22_000 * 41.25)
    assert seen.sold == pytest.approx(41_250)
    # One went from 40,000 to 60,000 shares and the other doubled.
    assert seen.median_stake_increase == pytest.approx((0.5 + 1.0) / 2)


def test_the_same_trade_reported_twice_counts_once() -> None:
    amended = parse_form4(form4(document_type="4/A"), FILED + timedelta(days=2), "amended")
    assert summarise([*read(), *amended], DAY, 90).bought == pytest.approx(412_500)


def test_a_trade_is_invisible_until_it_is_filed() -> None:
    assert summarise(read(), date(2026, 3, 3), 90).buyers == 0
    assert summarise(read(), FILED, 90).buyers == 1


def test_old_trades_drop_out_of_the_window() -> None:
    assert summarise(read(), date(2026, 5, 30), 90).buyers == 1
    assert summarise(read(), date(2026, 5, 31), 90).buyers == 0


def test_one_purchase_reported_by_a_fund_and_its_manager_is_one_buyer() -> None:
    twice = [*read(owner=501), *read(owner=502)]
    activity = summarise(twice, DAY, 90)
    assert (activity.buyers, activity.bought) == (1, pytest.approx(412_500))
    sales = [*read(owner=501, code="S"), *read(owner=502, code="S")]
    assert summarise(sales, DAY, 90).sold == pytest.approx(825_000)


def test_a_corrected_filing_never_adds_to_the_original() -> None:
    original = read(shares=10_000)
    fixed = parse_form4(form4(shares=4_000, document_type="4/A"), FILED, "0000000001-26-000002")
    assert fixed[0].amended
    assert summarise([*original, *fixed], DAY, 90).bought == pytest.approx(4_000 * 41.25)
    bigger = parse_form4(form4(shares=90_000, document_type="4/A"), FILED, "0000000001-26-000003")
    assert summarise([*original, *bigger], DAY, 90).bought == pytest.approx(412_500)
