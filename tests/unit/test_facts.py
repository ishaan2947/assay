from __future__ import annotations

import copy
import dataclasses
import json
from datetime import date, timedelta
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from assay.data.facts import FactBook, Fundamentals
from assay.demo import DemoFiler
from tests.fixtures.filer import steady_grower

FILER = steady_grower()
PAYLOAD = FILER.payload()
BOOK = FactBook.from_json(PAYLOAD)
REVENUE = "RevenueFromContractWithCustomerExcludingAssessedTax"
CASH_FLOW = "NetCashProvidedByUsedInOperatingActivities"
CAPEX = "PaymentsToAcquirePropertyPlantAndEquipment"


def view(day: date, book: FactBook = BOOK) -> Fundamentals:
    found = book.as_of(day)
    assert found is not None
    return found


def truth(tag: str, n: int, filer: DemoFiler = FILER) -> float:
    """The real total for the four quarters ending with quarter ``n``."""
    return sum(filer.flows[tag](i) for i in range(n - 3, n + 1))


@pytest.mark.parametrize("n", range(8, 24))
def test_trailing_years_are_exact_after_every_filing(n: int) -> None:
    seen = view(FILER.filed(n))
    assert seen.period_end == FILER.quarter_end(n)
    assert seen.revenue == pytest.approx(truth(REVENUE, n))
    assert seen.revenue_prior == pytest.approx(truth(REVENUE, n - 4))
    assert seen.operating_income == pytest.approx(0.2 * truth(REVENUE, n))
    assert seen.free_cash_flow == pytest.approx(truth(CASH_FLOW, n) - truth(CAPEX, n))
    assert seen.free_cash_flow_prior == pytest.approx(truth(CASH_FLOW, n - 4) - truth(CAPEX, n - 4))
    assert seen.debt == pytest.approx(650e6)
    assert seen.cash == pytest.approx(900e6 + 10e6 * n)
    assert seen.revenue_growth_by_quarter[:3] == pytest.approx([1.02**4 - 1] * 3)


@pytest.mark.parametrize("n", range(8, 24))
def test_share_counts_are_never_subtracted(n: int) -> None:
    seen = view(FILER.filed(n))
    assert seen.shares == pytest.approx(100e6 - 0.2e6 * n)
    assert seen.diluted_shares == pytest.approx(101e6 - 0.2e6 * n)
    assert seen.diluted_shares_prior == pytest.approx(101e6 - 0.2e6 * (n - 4))


def test_nothing_is_known_before_it_is_filed() -> None:
    n = 14
    the_day_before = view(FILER.filed(n) - timedelta(days=1))
    assert the_day_before.period_end == FILER.quarter_end(n - 1)
    assert BOOK.as_of(FILER.filed(0) - timedelta(days=1)) is None


@settings(max_examples=40, deadline=None)
@given(st.integers(200, 2300), st.floats(0.01, 100))
def test_the_future_cannot_change_the_past(offset: int, factor: float) -> None:
    """Corrupt every fact filed after a day. What was known on that day must not move."""
    day = date(2018, 1, 1) + timedelta(days=offset)
    altered: dict[str, Any] = copy.deepcopy(PAYLOAD)
    for taxonomy in altered["facts"].values():
        for tag in taxonomy.values():
            for rows in tag["units"].values():
                for row in rows:
                    if row["filed"] > day.isoformat():
                        row["val"] *= factor
    assert FactBook.from_json(altered).as_of(day) == BOOK.as_of(day)


def test_a_restatement_counts_only_once_it_is_published() -> None:
    altered = copy.deepcopy(PAYLOAD)
    n = 11  # The final quarter of 2020, first reported in February 2021.
    restated_on = date(2021, 6, 15)
    rows = altered["facts"]["us-gaap"][REVENUE]["units"]["USD"]
    original = next(r for r in rows if r["accn"] == f"demo-{n}")
    rows.append({**original, "val": original["val"] * 0.8, "filed": restated_on.isoformat()})
    book = FactBook.from_json(altered)
    before = view(restated_on - timedelta(days=1), book)
    assert before.annual_revenue[0] == pytest.approx(truth(REVENUE, n))
    after = view(restated_on, book)
    assert after.annual_revenue[0] == pytest.approx(0.8 * truth(REVENUE, n))


def test_a_missing_quarter_leaves_a_gap_rather_than_a_guess() -> None:
    altered = copy.deepcopy(PAYLOAD)
    for tag in altered["facts"]["us-gaap"].values():
        for unit, rows in tag["units"].items():
            tag["units"][unit] = [r for r in rows if r["accn"] != "demo-17"]
    seen = view(FILER.filed(18), FactBook.from_json(altered))
    assert seen.period_end == FILER.quarter_end(18)
    assert seen.free_cash_flow is None


def test_a_change_of_revenue_tag_keeps_the_history() -> None:
    altered = copy.deepcopy(PAYLOAD)
    gaap = altered["facts"]["us-gaap"]
    rows = gaap[REVENUE]["units"]["USD"]
    gaap["SalesRevenueNet"] = {"units": {"USD": [r for r in rows if r["end"] < "2020-01-01"]}}
    gaap[REVENUE]["units"]["USD"] = [r for r in rows if r["end"] >= "2020-01-01"]
    n = 9
    seen = view(FILER.filed(n), FactBook.from_json(altered))
    assert seen.revenue_prior == pytest.approx(truth(REVENUE, n - 4))
    assert len(view(FILER.filed(23), FactBook.from_json(altered)).annual_revenue) == 5


def test_fiscal_calendars_that_drift_still_line_up() -> None:
    """A retailer's quarters of 12, 12, 12 and 16 weeks, with year ends that move by a day."""
    rows, start = [], date(2019, 1, 28)
    ends = []
    for n in range(12):
        end = start + timedelta(weeks=16 if n % 4 == 3 else 12) - timedelta(days=1)
        filed = (end + timedelta(days=30)).isoformat()
        rows.append({"start": start.isoformat(), "end": end.isoformat(), "val": 100.0 + n})
        rows[-1] |= {"filed": filed, "form": "10-Q"}
        ends.append(end)
        start = end + timedelta(days=1)
    payload = {"cik": 2, "facts": {"us-gaap": {"Revenues": {"units": {"USD": rows}}}}}
    seen = view(date(2022, 6, 1), FactBook.from_json(payload))
    assert seen.revenue == pytest.approx(108 + 109 + 110 + 111)
    assert seen.revenue_prior == pytest.approx(104 + 105 + 106 + 107)


def test_the_cached_form_loses_nothing() -> None:
    again = FactBook.from_compact(json.loads(json.dumps(BOOK.to_compact())))
    assert again == BOOK
    assert BOOK.last_report == FILER.filed(23)


def test_a_shorter_timeline_ends_the_same_way() -> None:
    since = date(2022, 6, 1)
    whole, recent = list(BOOK.timeline()), list(BOOK.timeline(since=since))
    assert recent[0].filed <= since
    assert len(recent) < len(whole)
    ignoring = {"reported_on": date.min}
    assert [dataclasses.replace(v, **ignoring) for v in recent] == [
        dataclasses.replace(v, **ignoring) for v in whole[-len(recent) :]
    ]


def test_foreign_filers_have_no_quarterly_report() -> None:
    payload = FILER.payload()
    for taxonomy in payload["facts"].values():
        for body in taxonomy.values():
            for rows in body["units"].values():
                for row in rows:
                    row["form"] = "20-F"
    assert FactBook.from_json(payload).last_report is None
