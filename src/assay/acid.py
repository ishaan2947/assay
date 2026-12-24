"""The acid test: fourteen attempts to destroy a promising stock.

Each test returns one reaction. A veto rejects the stock whatever its grade. An answer of "unknown"
is not a pass: a strike needs every test to have been answered.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

import numpy as np

from assay.config import Acid, LayerName
from assay.data.edgar import Company, Filing
from assay.data.facts import Fundamentals
from assay.data.http import ProviderError
from assay.data.prices import PriceHistory
from assay.scoring.measure import Valuation, debt_ceiling, liquid_funds

Verdict = Literal["pass", "veto", "unknown"]

_EARNINGS = "2.02"
_NON_RELIANCE = "4.02"
_BANKRUPTCY = "1.03"
_DELISTING = "3.01"
_OFFERINGS = frozenset({"424B1", "424B3", "424B4", "424B5", "424B7"})
_DEALS = frozenset({"DEFM14A", "PREM14A", "DEFM14C", "SC TO-T", "SC 14D9", "SC 13E3", "425"})
_LATE = frozenset({"NT 10-K", "NT 10-Q", "NT 20-F"})


@dataclass(frozen=True, slots=True)
class Reaction:
    """The outcome of one test, in a sentence a person can check."""

    test: str
    verdict: Verdict
    finding: str
    layer: LayerName  # The stratum a veto breaks.
    url: str | None = None
    strain: float = (
        0.0  # How near a pass came to a veto, from 0 (nowhere near) to 1 (at the limit).
    )


@dataclass(frozen=True, slots=True)
class Sample:
    """Everything the tests may look at, all of it as known on ``day``."""

    day: date
    fundamentals: Fundamentals
    valuation: Valuation | None
    history: PriceHistory
    company: Company
    read: Callable[[Filing], str]  # Fetches a filing's text.

    def filings(self, within_days: int) -> Iterator[Filing]:
        since = self.day - timedelta(days=within_days)
        return (f for f in self.company.filings if since < f.filed <= self.day)

    def reported(self, item: str, within_days: int) -> Filing | None:
        """The latest 8-K carrying ``item``."""
        return next(
            (f for f in self.filings(within_days) if f.form.startswith("8-K") and item in f.items),
            None,
        )


def _money(amount: float) -> str:
    for size, word in ((1e9, "billion"), (1e6, "million")):
        if abs(amount) >= size:
            return f"${amount / size:,.1f} {word}"
    return f"${amount:,.0f}"


def _percent(share: float) -> str:
    return f"{share * 100:.0f}%"


def dilution(s: Sample, rules: Acid) -> Reaction:
    now, before = s.fundamentals.diluted_shares, s.fundamentals.diluted_shares_prior
    if now is None or before is None or before <= 0:
        return Reaction("dilution", "unknown", "Share counts were not comparable", "momentum")
    grew = now / before - 1
    if grew > rules.max_share_growth:
        return Reaction(
            "dilution", "veto", f"Share count grew {_percent(grew)} in a year", "momentum"
        )
    change = "fell" if grew < 0 else "grew"
    return Reaction(
        "dilution",
        "pass",
        f"Share count {change} {abs(grew) * 100:.1f}% in a year",
        "momentum",
        strain=max(0.0, grew) / rules.max_share_growth,
    )


_SELLS_SHARES = re.compile(
    r"\bshares\s+of\s+(?:our\s+|its\s+|the\s+company.s\s+)?(?:class\s+[a-z]\s+)?common\s+stock\b",
    re.IGNORECASE,
)
_SELLS_DEBT = re.compile(r"\b(?:senior|subordinated|convertible)?\s*notes\s+due\b", re.IGNORECASE)


def offering(s: Sample, rules: Acid) -> Reaction:
    for filing in s.filings(rules.recent_offering_days):
        if filing.form not in _OFFERINGS:
            continue
        cover = s.read(filing)[:6000]
        if _SELLS_SHARES.search(cover) and not _SELLS_DEBT.search(cover):
            days = (s.day - filing.filed).days
            return Reaction(
                "offering", "veto", f"Shares were offered {days} days ago", "momentum", filing.url
            )
    return Reaction(
        "offering", "pass", f"No share offering in {rules.recent_offering_days} days", "momentum"
    )


_DOUBT = re.compile(r"substantial\s+doubt", re.IGNORECASE)
_HEDGE = re.compile(
    r"\b(whether|if|could|may|might|would|no|not|never|alleviat\w*|mitigat\w*|evaluat\w*"
    r"|assess\w*|determin\w*|unless|in\s+the\s+event|any)\b",
    re.IGNORECASE,
)


def going_concern_warning(text: str) -> str | None:
    """The sentence stating that survival is in doubt, ignoring boilerplate and what-ifs."""
    for match in _DOUBT.finditer(text):
        begin = max(text.rfind(". ", 0, match.start()) + 2, match.start() - 400, 0)
        stop = text.find(". ", match.end())
        end = min(stop if stop != -1 else len(text), match.end() + 400)
        sentence = text[begin:end]
        if "going concern" in sentence.lower() and not _HEDGE.search(sentence):
            return sentence.strip()
    return None


def going_concern(s: Sample, rules: Acid) -> Reaction:  # noqa: ARG001 - all tests look alike
    annual = s.company.latest("10-K", "10-KT", "20-F", "40-F", by=s.day)
    interim = s.company.latest("10-Q", "10-QT", by=s.day)
    if annual is None:
        return Reaction("going_concern", "unknown", "No annual report to read", "quality")
    for filing in (interim, annual):
        if filing is not None and going_concern_warning(s.read(filing)):
            return Reaction(
                "going_concern",
                "veto",
                f"The {filing.form} doubts it can stay in business",
                "quality",
                filing.url,
            )
    return Reaction(
        "going_concern",
        "pass",
        f"No going-concern warning in the {annual.form} filed {annual.filed:%b %Y}",
        "quality",
        annual.url,
    )


def restatement(s: Sample, rules: Acid) -> Reaction:
    filing = s.reported(_NON_RELIANCE, rules.restatement_lookback_days)
    if filing:
        return Reaction(
            "restatement",
            "veto",
            f"Told investors in {filing.filed:%b %Y} not to rely on past accounts",
            "quality",
            filing.url,
        )
    return Reaction("restatement", "pass", "No withdrawn accounts in two years", "quality")


def late_filing(s: Sample, rules: Acid) -> Reaction:
    for filing in s.filings(rules.late_filing_lookback_days):
        if filing.form in _LATE:
            return Reaction(
                "late_filing",
                "veto",
                f"Missed a reporting deadline in {filing.filed:%b %Y}",
                "quality",
                filing.url,
            )
    return Reaction("late_filing", "pass", "Every report in a year was on time", "quality")


_MOVED_BY_CHOICE = re.compile(
    r"\b(voluntar\w+|transfer\w*\s+(?:the|its|of)\s+(?:stock\s+)?listing)"
)


def distress(s: Sample, rules: Acid) -> Reaction:
    bankrupt = s.reported(_BANKRUPTCY, rules.distress_lookback_days)
    if bankrupt:
        return Reaction(
            "distress", "veto", "Reported a bankruptcy or receivership", "quality", bankrupt.url
        )
    notice = s.reported(_DELISTING, rules.distress_lookback_days)
    # The same form item covers a company choosing to move between exchanges.
    if notice and not _MOVED_BY_CHOICE.search(s.read(notice).lower()):
        return Reaction(
            "distress",
            "veto",
            f"Received a delisting notice in {notice.filed:%b %Y}",
            "quality",
            notice.url,
        )
    return Reaction("distress", "pass", "No bankruptcy or delisting notice", "quality")


def debt_due(s: Sample, rules: Acid) -> Reaction:
    f = s.fundamentals
    funds, due = liquid_funds(f), f.debt_current
    ceiling = debt_ceiling(f)
    if due is None and ceiling is not None and funds is not None and ceiling <= funds:
        return Reaction("debt_due", "pass", "Cash covers everything it could owe", "quality")
    if funds is None or due is None or f.free_cash_flow is None:
        return Reaction("debt_due", "unknown", "Debt due within a year not reported", "quality")
    means = funds + f.free_cash_flow
    if due > 0 and (means <= 0 or due / means > rules.max_debt_due_to_liquidity):
        return Reaction(
            "debt_due",
            "veto",
            f"{_money(due)} of debt due within a year, {_money(max(0.0, means))} to meet it",
            "quality",
        )
    return Reaction(
        "debt_due",
        "pass",
        f"{_money(due)} of debt due within a year, {_money(means)} to meet it",
        "quality",
        strain=due / means / rules.max_debt_due_to_liquidity if means > 0 else 0.0,
    )


def interest_cover(s: Sample, rules: Acid) -> Reaction:
    f = s.fundamentals
    ceiling, funds = debt_ceiling(f), liquid_funds(f)
    if f.debt == 0 or (ceiling is not None and funds is not None and ceiling <= funds):
        return Reaction("interest_cover", "pass", "No net debt to service", "quality")
    interest, assumed = f.interest_expense, ""
    if interest is None and ceiling is not None:
        interest = ceiling * rules.unreported_interest_rate
        assumed = f", assuming {_percent(rules.unreported_interest_rate)} interest"
    if interest is None or f.operating_income is None:
        return Reaction("interest_cover", "unknown", "Interest bill not reported", "quality")
    if interest <= 0:
        return Reaction("interest_cover", "pass", "Earns more interest than it pays", "quality")
    cover = f.operating_income / interest
    if cover < rules.min_interest_cover:
        # A guess is enough to withhold approval but not to condemn.
        verdict: Verdict = "unknown" if assumed else "veto"
        text = f"Operating profit covers interest only {max(0.0, cover):.1f} times{assumed}"
        return Reaction("interest_cover", verdict, text, "quality")
    return Reaction(
        "interest_cover",
        "pass",
        f"Operating profit covers interest {min(cover, 99):.0f} times{assumed}",
        "quality",
        strain=rules.min_interest_cover / cover,
    )


def value_trap(s: Sample, rules: Acid) -> Reaction:
    f = s.fundamentals
    years = f.annual_revenue
    streak = 0
    while streak + 1 < len(years) and years[streak] < years[streak + 1]:
        streak += 1
    if streak >= rules.trap_years_shrinking:
        return Reaction("value_trap", "veto", f"Revenue has fallen {streak} years running", "value")
    if (
        f.revenue is None
        or f.revenue_prior is None
        or f.operating_income is None
        or f.operating_income_prior is None
        or min(f.revenue, f.revenue_prior) <= 0
        or len(years) <= rules.trap_years_shrinking
    ):
        return Reaction("value_trap", "unknown", "Too little history to rule out decline", "value")
    change = f.revenue / f.revenue_prior - 1
    margin_change = f.operating_income / f.revenue - f.operating_income_prior / f.revenue_prior
    if change <= -rules.trap_revenue_fall and margin_change < 0:
        return Reaction(
            "value_trap",
            "veto",
            f"Revenue down {_percent(-change)} in a year with margins shrinking",
            "value",
        )
    word = "up" if change >= 0 else "down"
    return Reaction(
        "value_trap",
        "pass",
        f"Revenue {word} {_percent(abs(change))} over the last year",
        "value",
        strain=min(1.0, max(0.0, -change) / rules.trap_revenue_fall),
    )


def one_off_earnings(s: Sample, rules: Acid) -> Reaction:
    test, f = "one_off_earnings", s.fundamentals
    pretax, operating, net = f.pretax_income, f.operating_income, f.net_income
    cash = f.operating_cash_flow
    if pretax is None or operating is None or net is None or cash is None:
        return Reaction(test, "unknown", "Profit could not be broken down", "value")
    if net > 0 and cash / net < rules.min_cash_backing:
        backing = _percent(max(0.0, cash / net))
        return Reaction(test, "veto", f"Only {backing} of profit arrived as cash", "value")
    if pretax > 0:
        # Whatever pre-tax profit exceeds operating profit did not come from running the business.
        outside = max(f.one_off_gains or 0.0, pretax - operating) / pretax
        if outside > rules.max_one_off_share:
            text = f"{_percent(outside)} of pre-tax profit came from outside the business"
            return Reaction(test, "veto", text, "value")
        if (net - pretax) / pretax > rules.max_one_off_share:
            return Reaction(test, "veto", "A tax windfall inflated net profit", "value")
        if outside > 0:
            text = f"{_percent(outside)} of pre-tax profit came from outside the business"
            return Reaction(test, "pass", text, "value", strain=outside / rules.max_one_off_share)
    return Reaction(test, "pass", "Profit came from operations and cash", "value")


def expected_results(company: Company, day: date) -> date | None:
    """When the next results are likely, judging by when they came out a year ago."""
    past = [
        f.filed
        for f in company.filings
        if f.form.startswith("8-K") and _EARNINGS in f.items and f.filed <= day
    ]
    if not past:
        past = [f.filed for f in company.filings if f.form in ("10-Q", "10-K") and f.filed <= day]
    a_year_on = [d + timedelta(days=364) for d in past]
    upcoming = [d for d in a_year_on if d >= day - timedelta(days=3)]
    # Nothing is due again for some weeks after a company has just reported.
    if past and upcoming and (day - max(past)).days < 45:
        upcoming = [d for d in upcoming if (d - max(past)).days >= 45]
    return min(upcoming, default=None)


def imminent_earnings(s: Sample, rules: Acid) -> Reaction:
    due = expected_results(s.company, s.day)
    if due is None:
        return Reaction("imminent_earnings", "unknown", "No pattern of results dates", "momentum")
    days = (due - s.day).days
    if days <= rules.earnings_blackout_days:
        return Reaction(
            "imminent_earnings", "veto", f"Results are expected around {due:%d %b %Y}", "momentum"
        )
    return Reaction(
        "imminent_earnings",
        "pass",
        f"Next results expected in about {days} days",
        "momentum",
        strain=rules.earnings_blackout_days / days,
    )


def pending_deal(s: Sample, rules: Acid) -> Reaction:
    for filing in s.filings(rules.deal_lookback_days):
        if filing.form in _DEALS:
            return Reaction(
                "pending_deal",
                "veto",
                f"A takeover or merger filing was made in {filing.filed:%b %Y}",
                "value",
                filing.url,
            )
    return Reaction("pending_deal", "pass", "No takeover or merger filings", "value")


def below_cash(s: Sample, rules: Acid) -> Reaction:  # noqa: ARG001 - all tests look alike
    if s.valuation is None:
        return Reaction("below_cash", "unknown", "Could not be valued", "value")
    if s.valuation.enterprise_value <= 0:
        return Reaction(
            "below_cash", "veto", "Priced below its own cash, so the accounts are in doubt", "value"
        )
    return Reaction("below_cash", "pass", "Priced above its net cash", "value")


def fresh_shock(s: Sample, rules: Acid) -> Reaction:
    """Has something happened that the filings cannot show yet?"""
    seen = s.history.until(s.day).since(s.day - timedelta(days=365))
    if len(seen) < 2:
        return Reaction("fresh_shock", "unknown", "Not enough price history", "dislocation")
    recent = seen.close[-(rules.shock_window_sessions + 1) :]
    worst = float(np.min(recent[1:] / recent[:-1])) - 1 if len(recent) > 1 else 0.0
    if worst <= -rules.shock_fall:
        return Reaction(
            "fresh_shock",
            "veto",
            f"Fell {_percent(-worst)} in one day, too recently for filings to explain",
            "dislocation",
        )
    peak = float(seen.close.max())
    depth = 1 - float(seen.close[-1]) / peak
    if depth < rules.shock_fall:
        return Reaction("fresh_shock", "pass", "No large fall to explain", "dislocation")
    at_report = seen.until(s.fundamentals.reported_on)
    if not len(at_report):
        return Reaction("fresh_shock", "unknown", "No price when it last reported", "dislocation")
    before = 1 - float(at_report.close[-1]) / float(at_report.close.max())
    share = min(1.0, max(0.0, before / depth))
    text = f"{_percent(1 - share)} of its fall came after the last report"
    if share < rules.min_fall_before_report:
        return Reaction("fresh_shock", "veto", text, "dislocation")
    strain = (1 - share) / (1 - rules.min_fall_before_report)
    return Reaction("fresh_shock", "pass", text, "dislocation", strain=strain)


TESTS: tuple[Callable[[Sample, Acid], Reaction], ...] = (
    dilution,
    offering,
    going_concern,
    restatement,
    late_filing,
    distress,
    debt_due,
    interest_cover,
    value_trap,
    one_off_earnings,
    imminent_earnings,
    pending_deal,
    below_cash,
    fresh_shock,
)


def run(sample: Sample, rules: Acid) -> tuple[Reaction, ...]:
    """Pour every acid on the sample. All tests run, so the record shows every failure."""
    reactions = []
    for test in TESTS:
        try:
            reactions.append(test(sample, rules))
        except ProviderError:
            text = "A filing it needs could not be fetched"
            reactions.append(Reaction(test.__name__, "unknown", text, "quality"))
    return tuple(reactions)
