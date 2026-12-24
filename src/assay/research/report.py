"""The replay's results in Markdown, for the README and for the workflow's own page."""

from __future__ import annotations

from collections.abc import Iterable

from assay.phrasing import day_text, listed, whole_percent
from assay.research.summary import Group, Results, Stat


def verdict(group: Group, what: str) -> str:
    """Whether a group beat the market, in words that claim no more than the numbers allow."""
    most = max(s.count for s in group.stats)
    if all(s.edge is None for s in group.stats):
        if not most:
            return f"There were no {what} to judge by."
        few = f"was only one {what.removesuffix('s')}" if most == 1 else f"were only {most} {what}"
        return f"There {few} to judge by, which is too few to say anything."
    told = [s for s in group.stats if s.low is not None and s.high is not None]
    if not told:
        return f"The period is too short to tell what {most:,} {what} owe to luck."
    ahead = [s.days for s in told if s.low is not None and s.low > 0]
    behind = [s.days for s in told if s.high is not None and s.high < 0]
    even = [s.days for s in told if s.days not in (*ahead, *behind)]
    who = f"The {most:,} {what}"
    more = "by more than luck would explain"
    if ahead and behind:
        return (
            f"{who} beat SPY over {listed(ahead)} days but trailed it over {listed(behind)}, "
            f"both {more}."
        )
    if ahead:
        rest = f", but not over {listed(even)}" if even else ""
        return f"{who} beat SPY over {listed(ahead)} days {more}{rest}."
    if behind:
        return f"{who} did not beat SPY. Over {listed(behind)} days they trailed it {more}."
    return f"{who} did not reliably beat SPY over {listed(even).replace(' and ', ' or ')} days."


def answer(results: Results) -> str:
    """Does it work? Strikes first, then the finalists they were picked from."""
    strikes = verdict(results.group("Strikes"), "strikes")
    finalists = verdict(results.group("Finalists"), "finalists")
    who, _, how = finalists.partition(" did not ")
    if how and strikes.endswith(f" did not {how}"):
        return f"{strikes} Nor did {who[0].lower()}{who[1:]} they were picked from."
    return f"{strikes} {finalists}"


def points(share: float) -> str:
    """A difference in percentage points, such as ``+1.2`` or ``−0.4``."""
    rounded = round(share * 100, 1) or 0.0
    return f"{rounded:+.1f}".replace("-", "−") if rounded else "0.0"


def cell(stat: Stat) -> str:
    if stat.edge is None:
        return "too few"
    if stat.low is None or stat.high is None:
        return points(stat.edge)
    return f"{points(stat.edge)} ({points(stat.low)} to {points(stat.high)})"


def _table(groups: Iterable[Group], first: str) -> list[str]:
    rows = [
        f"| {g.name} | {g.stats[0].count:,} | {' | '.join(map(cell, g.stats))} |" for g in groups
    ]
    days = [f"{s.days} days" for s in next(iter(groups)).stats]
    return [f"| {first} | Finds | {' | '.join(days)} |", f"|---|--:|{'--:|' * len(days)}", *rows]


def markdown(results: Results) -> str:
    """The verdict, then every group and grade at every distance."""
    r = results
    lines = [
        f"**{answer(r)}**",
        "",
        f"{r.weeks} weekly surveys from {day_text(r.first)} to {day_text(r.last)}, each drilling "
        f"about {round(r.drilled_a_week, -1):,.0f} companies. Stocks reached the acid test "
        f"{r.finalists:,} times: {r.rejected['vetoed']:,} were vetoed, "
        f"{r.rejected['short of the bar']:,} fell short of the bar and {r.rejected['struck']:,} "
        "struck. Below, a company counts once every 90 days.",
        "",
        "Percentage points ahead of SPY on average, after costs. In brackets is the 90% range that "
        "luck leaves open.",
        "",
        *_table(r.groups, "Group"),
        "",
        *_table(r.bands, "Grade"),
    ]
    return "\n".join(lines)


def quality(results: Results) -> str:
    """How much of the past the replay could see, for anybody checking the machinery."""
    r = results
    away = ", ".join(f"{count:,.0f} {why}" for why, count in r.turned_away.items())
    years = ", ".join(f"{year} {points(change)}%" for year, change in r.benchmark.items())
    seldom = sorted(r.known.items(), key=lambda item: item[1])
    known = ", ".join(f"{name} {whole_percent(share)}" for name, share in seldom)
    return "\n".join(
        [
            f"- Dollars traded that could be tied to a company: {r.linked:.1%}",
            f"- Companies: {r.companies:,}. Turned away each week: {away}",
            f"- Prices up to {day_text(r.prices_to)}. SPY without dividends: {years}",
            f"- Evidence known when drilled: {known}",
            f"- Thresholds: {r.config}. Costs: {r.cost_bps_per_side:g} basis points a side",
        ]
    )
