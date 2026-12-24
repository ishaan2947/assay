from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from itertools import pairwise
from typing import Any

import pytest

from assay import acid
from assay.config import load
from assay.data.edgar import Company, Filing
from assay.data.facts import FactBook
from assay.data.http import ProviderError
from assay.data.prices import PriceHistory
from assay.scoring.measure import valuation
from tests.fixtures.filer import steady_grower

RULES = load().acid
DAY = date(2023, 12, 1)
FUNDAMENTALS = list(FactBook.from_json(steady_grower().payload()).timeline(until=DAY))[-1]
CLEAN = "The annual report. There were no unusual matters."


def filing(form: str, days_ago: int, *items: str) -> Filing:
    when = DAY - timedelta(days=days_ago)
    return Filing(1, form, when, f"0000000001-23-{days_ago:06d}", items, "doc.htm")


# Results come out about 27, 118, 209 and 300 days before DAY, so the next are two months away.
ROUTINE = (
    filing("8-K", 27, "2.02", "9.01"),
    filing("10-Q", 26),
    filing("8-K", 118, "2.02"),
    filing("10-Q", 117),
    filing("8-K", 209, "2.02"),
    filing("8-K", 300, "2.02"),
    filing("10-K", 280),
)


def path(*levels: tuple[int, float]) -> PriceHistory:
    """Prices through (days ago, level) points, one a weekday."""
    days = [DAY - timedelta(days=i) for i in range(levels[0][0], -1, -1)]
    days = [d for d in days if d.weekday() < 5]
    out = []
    for day in days:
        ago = (DAY - day).days
        for (a, pa), (b, pb) in pairwise(levels):
            if a >= ago >= b:
                out.append(pa + (pb - pa) * (a - ago) / (a - b))
                break
    return PriceHistory.build(days, out)


#: Fell by 45% long before the last report, then went sideways.
OLD_FALL = path((364, 100), (200, 100), (120, 56), (0, 55))


def sample(
    *extra: Filing,
    text: str = CLEAN,
    history: PriceHistory = OLD_FALL,
    filings: tuple[Filing, ...] = ROUTINE,
    **changes: Any,
) -> acid.Sample:
    f = dataclasses.replace(FUNDAMENTALS, **changes)
    everything = sorted((*extra, *filings), key=lambda x: x.filed, reverse=True)
    company = Company(1, "Demo Test Data Inc", 3571, tuple(everything))
    return acid.Sample(DAY, f, valuation(f, history, DAY), history, company, lambda _: text)


def verdicts(s: acid.Sample) -> dict[str, str]:
    return {r.test: r.verdict for r in acid.run(s, RULES)}


def finding(s: acid.Sample, test: str) -> str:
    return next(r.finding for r in acid.run(s, RULES) if r.test == test)


def test_a_sound_company_survives_every_test() -> None:
    assert set(verdicts(sample()).values()) == {"pass"}
    assert len(verdicts(sample())) == len(acid.TESTS) == 14


@pytest.mark.parametrize(
    ("test", "changes"),
    [
        ("dilution", {"diluted_shares": 120e6, "diluted_shares_prior": 100e6}),
        ("debt_due", {"debt_current": 9e9}),
        ("interest_cover", {"debt": 9e9, "interest_expense": 2e9}),
        ("value_trap", {"annual_revenue": (4e9, 5e9, 6e9, 7e9, 7e9)}),
        ("value_trap", {"revenue": 4e9, "revenue_prior": 8e9, "operating_income": 1e8}),
        ("one_off_earnings", {"one_off_gains": 5e8}),
        ("one_off_earnings", {"operating_income": 1e8}),
        ("one_off_earnings", {"operating_cash_flow": 1e8}),
        ("one_off_earnings", {"net_income": 9e9, "operating_cash_flow": 9e9}),
        ("below_cash", {"cash": 1e12}),
    ],
)
def test_bad_numbers_are_vetoed(test: str, changes: dict[str, Any]) -> None:
    assert verdicts(sample(**changes))[test] == "veto"


@pytest.mark.parametrize(
    ("test", "bad"),
    [
        ("restatement", filing("8-K", 400, "4.02")),
        ("late_filing", filing("NT 10-Q", 100)),
        ("distress", filing("8-K", 50, "1.03")),
        ("distress", filing("8-K", 50, "3.01")),
        ("pending_deal", filing("DEFM14A", 30)),
        ("pending_deal", filing("SC TO-T", 30)),
    ],
)
def test_bad_filings_are_vetoed_with_a_link(test: str, bad: Filing) -> None:
    reaction = next(r for r in acid.run(sample(bad), RULES) if r.test == test)
    assert reaction.verdict == "veto"
    assert reaction.url == bad.url


def test_old_trouble_is_forgiven() -> None:
    old = (filing("8-K", 800, "4.02"), filing("NT 10-K", 400), filing("8-K", 400, "3.01"))
    assert set(verdicts(sample(*old)).values()) == {"pass"}


def test_switching_exchange_is_not_distress() -> None:
    moved = "The Company elected to voluntarily transfer its listing to Nasdaq."
    assert verdicts(sample(filing("8-K", 50, "3.01"), text=moved))["distress"] == "pass"


def test_only_share_offerings_count_as_offerings() -> None:
    shares = "We are offering 5,000,000 shares of our common stock."
    notes = "$500,000,000 aggregate principal amount of 5.1% Senior Notes due 2033."
    prospectus = filing("424B5", 20)
    assert verdicts(sample(prospectus, text=shares))["offering"] == "veto"
    assert verdicts(sample(prospectus, text=notes))["offering"] == "pass"
    assert verdicts(sample(filing("424B5", 120), text=shares))["offering"] == "pass"


WARNING = (
    "We have recurring losses. These conditions raise substantial doubt about the Company's "
    "ability to continue as a going concern. Management has plans."
)
BOILERPLATE = [
    "Management evaluates whether there are conditions that raise substantial doubt about the "
    "Company's ability to continue as a going concern.",
    "If we cannot refinance, there could be substantial doubt about our ability to continue as a "
    "going concern.",
    "There is no substantial doubt about its ability to continue as a going concern.",
    "The plans alleviate the substantial doubt about its ability to continue as a going concern.",
    "There is substantial doubt that the weather will improve.",
]


def test_going_concern_warnings_are_told_apart_from_boilerplate() -> None:
    assert acid.going_concern_warning(WARNING) is not None
    assert verdicts(sample(text=WARNING))["going_concern"] == "veto"
    for text in BOILERPLATE:
        assert acid.going_concern_warning(text) is None, text
    assert acid.going_concern_warning(" ".join([*BOILERPLATE, WARNING])) is not None


def test_a_fall_after_the_last_report_is_not_trusted() -> None:
    after = path((364, 100), (20, 98), (0, 55))
    assert verdicts(sample(history=after))["fresh_shock"] == "veto"
    assert "after the last report" in finding(sample(history=after), "fresh_shock")


def test_a_recent_one_day_crash_is_not_trusted() -> None:
    crash = path((364, 100), (6, 98), (5, 60), (0, 60))
    assert "in one day" in finding(sample(history=crash), "fresh_shock")


def test_results_due_within_a_week_are_a_veto() -> None:
    periodic = [f for f in ROUTINE if f.form != "8-K"]
    soon = (*periodic, filing("8-K", 90, "2.02"), filing("8-K", 360, "2.02"))
    s = sample(filings=soon)
    assert verdicts(s)["imminent_earnings"] == "veto"
    assert "around 5 Dec 2023" in finding(s, "imminent_earnings")


def test_having_just_reported_is_not_a_reason_to_wait() -> None:
    just_reported = (filing("8-K", 1, "2.02"), filing("8-K", 363, "2.02"), *ROUTINE[1:])
    due = acid.expected_results(sample(filings=just_reported).company, DAY)
    assert due is not None
    assert (due - DAY).days > 30


@pytest.mark.parametrize(
    ("test", "field"),
    [
        ("dilution", "diluted_shares"),
        ("debt_due", "debt_current"),
        ("value_trap", "revenue_prior"),
        ("one_off_earnings", "pretax_income"),
    ],
)
def test_missing_data_is_never_a_pass(test: str, field: str) -> None:
    owes = {"cash": 1e8, "debt": 9e8}  # Otherwise a cash pile answers the debt question by itself.
    assert verdicts(sample(**{**owes, field: None}))[test] == "unknown"


def test_unreported_interest_can_block_but_not_condemn() -> None:
    s = sample(interest_expense=None, debt=9e9, cash=1e8)
    assert verdicts(s)["interest_cover"] == "unknown"
    assert "assuming 10% interest" in finding(s, "interest_cover")


def test_every_finding_is_short_enough_to_read() -> None:
    worst = sample(
        filing("8-K", 40, "4.02"), filing("NT 10-Q", 100), debt_current=9e9, one_off_gains=5e8
    )
    for reaction in (*acid.run(sample(), RULES), *acid.run(worst, RULES)):
        assert len(reaction.finding) <= 80, reaction.finding


def test_an_unreadable_filing_is_unknown_not_fatal() -> None:
    def refuse(_: Filing) -> str:
        raise ProviderError("SEC EDGAR", "HTTP 503")

    s = dataclasses.replace(sample(filing("424B5", 20)), read=refuse)
    result = verdicts(s)
    assert result["offering"] == "unknown"
    assert result["going_concern"] == "unknown"
    assert result["dilution"] == "pass"


def test_strain_shows_which_test_came_closest() -> None:
    close = sample(diluted_shares=104e6, diluted_shares_prior=100e6)
    strain = {r.test: r.strain for r in acid.run(close, RULES)}
    assert max(strain, key=strain.__getitem__) == "dilution"
    assert strain["dilution"] == pytest.approx(0.8)
    assert all(0 <= value <= 1 for value in strain.values())
