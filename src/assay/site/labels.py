"""Plain names for everything the pages show, and how each reading is written out."""

from __future__ import annotations

from collections.abc import Callable

from assay.config import LayerName
from assay.phrasing import percent

LAYERS: dict[LayerName, tuple[str, str]] = {
    "momentum": ("Momentum", "Is the business itself improving?"),
    "conviction": ("Conviction", "Are several insiders buying with their own money?"),
    "dislocation": ("Dislocation", "Has the price broken away from the business?"),
    "value": ("Value", "Is it cheap against its own past and its sector?"),
    "quality": ("Quality", "Is this a good business?"),
}
#: What each layer looks at, for the key on the front page.
KEY: dict[LayerName, str] = {
    "momentum": "Revenue, margins and operating profit, against a year ago.",
    "conviction": "Purchases on the open market, from the forms they must file.",
    "dislocation": "It has to have fallen much further than sales, profit or cash.",
    "value": "What you pay for its operating profit and its free cash.",
    "quality": "Return on capital, free cash flow, margins and debt.",
}


def _signed_points(value: float) -> str:
    points = round(value * 100, 1)
    return f"{points:+g} points".replace("-", "−") if points else "0 points"


def _dollars(log10: float) -> str:
    amount = 10**log10
    if amount < 1000:
        return "nothing"
    if amount < 1e6:
        return f"about ${amount / 1e3:,.0f} thousand"
    return f"about ${amount / 1e6:,.1f} million"


#: Name of each piece of evidence, and how to write its reading.
EVIDENCE: dict[str, tuple[str, Callable[[float], str]]] = {
    "roic": ("Return on invested capital, after tax", percent),
    "fcf_margin": ("Share of revenue that becomes free cash", percent),
    "fcf_years_positive": ("Years of positive free cash flow", lambda v: f"{v:.0f} of 5"),
    "operating_margin": ("Operating margin", percent),
    "cash_conversion": ("Cash received for each dollar of profit", lambda v: f"${v:.2f}"),
    "net_debt_to_ebitda": ("Net debt, in years of operating cash profit", lambda v: f"{v:.1f}"),
    "own_ev_ebit_pct": (
        "Price for its profits, against its own five years",
        lambda v: f"cheaper than {100 - v:.0f}%",
    ),
    "own_fcf_yield_pct": (
        "Free cash flow yield, against its own five years",
        lambda v: f"better than {v:.0f}%",
    ),
    "sector_ebit_yield_pct": (
        "Profit yield, against its sector",
        lambda v: f"better than {v:.0f}%",
    ),
    "sector_fcf_yield_pct": (
        "Free cash flow yield, against its sector",
        lambda v: f"better than {v:.0f}%",
    ),
    "fcf_yield": ("Free cash flow yield", lambda v: f"about {percent(v)}"),
    "price_vs_business_gap": (
        "Fall in price beyond any fall in the business",
        lambda v: f"{v * 100:.0f} points",
    ),
    "sector_relative_fall": (
        "Fall in price beyond its sector's typical fall",
        lambda v: f"{v * 100:.0f} points",
    ),
    "sessions_since_low": ("Sessions since its lowest close in a year", lambda v: f"{v:.0f}"),
    "distinct_buyers": ("Insiders who bought on the open market", lambda v: f"{v:.0f}"),
    "dollars_bought_log10": ("How much they bought", _dollars),
    "senior_buyers": ("Chief executive, finance chief or chair", lambda v: f"{v:.0f} of them"),
    "median_stake_increase": ("Typical increase in their holding", percent),
    "buy_share_of_flow": ("Buying as a share of all insider dealing", percent),
    "revenue_growth": ("Revenue, against the same quarter a year ago", percent),
    "revenue_acceleration": ("Change in that growth since last quarter", _signed_points),
    "operating_margin_change": ("Operating margin, against a year ago", _signed_points),
    "operating_income_growth": ("Operating profit, against a year ago", percent),
    "quarters_growing": ("Quarters of growth in the last four", lambda v: f"{v:.0f} of 4"),
}

#: Each acid test in two words, and the question it asks.
ACID: dict[str, tuple[str, str]] = {
    "dilution": ("Dilution", "Has the share count grown by more than 5% in a year?"),
    "offering": ("Share offerings", "Has it sold new shares in the last 90 days?"),
    "going_concern": (
        "Going concern",
        "Do its latest reports say its survival is in substantial doubt?",
    ),
    "restatement": ("Restatements", "Has it withdrawn past accounts in the last two years?"),
    "late_filing": ("Late filings", "Has it missed a reporting deadline in the last year?"),
    "distress": ("Bankruptcy or delisting", "Has it reported either in the last year?"),
    "debt_due": (
        "Debt falling due",
        "Does it owe more within a year than its cash and a year of free cash flow?",
    ),
    "interest_cover": ("Interest cover", "Does profit cover the interest bill less than twice?"),
    "value_trap": (
        "Value trap",
        "Has revenue fallen three years running, or 10% in a year with shrinking margins?",
    ),
    "one_off_earnings": (
        "One-off earnings",
        "Did over a quarter of profit come from outside the business, or too little as cash?",
    ),
    "imminent_earnings": ("Results about to land", "Are results expected within a week?"),
    "pending_deal": ("Pending deals", "Is there a takeover or merger under way?"),
    "below_cash": ("Priced below its cash", "Does the market doubt the cash is really there?"),
    "fresh_shock": (
        "Unexplained news",
        "Did most of the fall come after the last report, or 20% of it in one recent day?",
    ),
}


def reading(name: str, value: float | None) -> str:
    return "not known" if value is None else EVIDENCE[name][1](value)
