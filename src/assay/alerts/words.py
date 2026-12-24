"""The words of an alert, written by rules from the public record.

Every sentence is built around measured figures, so there is nothing here that could be made up.
"""

from __future__ import annotations

from collections.abc import Iterator

from assay.alerts.polish import Editor, polish
from assay.config import LayerName
from assay.phrasing import money, percent
from assay.record import AcidResult, Specimen

MAX_BULLETS = 5
_ADJECTIVES: dict[LayerName, str] = {
    "quality": "high-quality",
    "value": "cheap",
    "dislocation": "beaten-down",
    "momentum": "improving",
}
#: What each acid test means for someone deciding whether to look closer.
_SO_WHAT = {
    "dilution": ", which shrinks each share's claim",
    "debt_due": ", a tight fit",
    "interest_cover": ", a thin cushion",
    "value_trap": ", so the decline may be real",
    "one_off_earnings": " and may not repeat",
    "imminent_earnings": " and could change the picture",
    "fresh_shock": ", so filings may not explain it",
}
_NARROW_ESCAPE = 0.4  # A strain of 1 would have been a veto.
_WEAKNESS: dict[LayerName, str] = {
    "quality": "it may be fragile",
    "value": "it may not be cheap",
    "dislocation": "the market may be right",
    "momentum": "growth may be fading",
}


def headline(s: Specimen) -> str:
    """Why this is a strike, in under eight words."""
    strong = s.strong_layers
    kinds = ", ".join(text for name, text in _ADJECTIVES.items() if name in strong)
    text = f"{kinds} business".strip()
    return f"{text}, insiders buying" if "conviction" in strong else text


def _strengths(s: Specimen) -> Iterator[tuple[float, str]]:
    """One sentence for each strong layer, with its score so the best can go first.

    Square brackets mark the facts, which an editor may move but never change.
    """

    def number(layer: LayerName, name: str) -> float:
        return s.measured(layer, name) or 0.0

    if s["quality"].strong:
        yield (
            s["quality"].score,
            f"[Earns {percent(number('quality', 'roic'))} on invested capital] and [turns "
            f"{percent(number('quality', 'fcf_margin'))} of revenue into free cash].",
        )
    if s["value"].strong:
        cheaper = number("value", "own_fcf_yield_pct")
        yield (
            s["value"].score,
            f"[Free cash flow yield near {percent(number('value', 'fcf_yield'))}, better than "
            f"{cheaper:.0f}% of its last five years].",
        )
    if s["dislocation"].strong and s.fall_from_high is not None:
        business = (
            f"the business shrank {percent(s.business_decline)} at worst"
            if s.business_decline
            else "sales, profit and cash grew"
        )
        yield (
            s["dislocation"].score,
            f"[Shares are {percent(s.fall_from_high)} off their 52-week high] while [{business}].",
        )
    if s["conviction"].strong:
        buyers = int(number("conviction", "distinct_buyers"))
        yield (
            s["conviction"].score,
            f"[{buyers} insiders bought {money(s.insiders_bought)} of stock on the open market "
            "in 90 days].",
        )
    if s["momentum"].strong:
        change = number("momentum", "operating_margin_change") * 100
        yield (
            s["momentum"].score,
            f"[Revenue up {percent(number('momentum', 'revenue_growth'))} on a year ago], "
            f"[operating margin {'up' if change >= 0 else 'down'} {abs(change):.1f} points].",
        )


def closest_call(s: Specimen) -> AcidResult | None:
    """The acid test that came nearest to rejecting this stock."""
    strained = [r for r in s.acid if r.strain > 0]
    return max(strained, key=lambda r: r.strain, default=None)


def risk(s: Specimen) -> str:
    """The biggest risk: a narrow escape in the acid test or, without one, the weakest layer."""
    close = closest_call(s)
    if close is not None and close.strain >= _NARROW_ESCAPE:
        finding = close.finding[0].lower() + close.finding[1:]
        return f"Biggest risk: {finding}{_SO_WHAT.get(close.test, '')}."
    # Insiders who are not buying are not a risk, so that layer is never named here.
    weakest = min((x for x in s.layers if x.layer in _WEAKNESS), key=lambda x: x.score)
    return (
        f"Biggest risk: {weakest.layer} scored only {weakest.score:.0f} of 100, "
        f"so {_WEAKNESS[weakest.layer]}."
    )


def bullets(s: Specimen, editor: Editor | None = None) -> tuple[str, ...]:
    """At most five lines, best evidence first and the biggest risk always last.

    No editor is ever shown the risk, so none can soften it.
    """
    best = sorted(_strengths(s), key=lambda pair: -pair[0])[: MAX_BULLETS - 1]
    return (*polish([text for _, text in best], editor), risk(s))
