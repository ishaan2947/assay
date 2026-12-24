"""What happened next: buying at the close after each find, and selling a fixed time later.

These are price changes only, for the stock and the market alike, because the public files carry no
dividends. A company that stopped trading is sold at its last price, whatever that was.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from assay.research.quotes import Days, Quotes, Share

#: A stock with no price for this many days is not trading.
_PATIENCE = 7


@dataclass(frozen=True, slots=True)
class Market:
    """The benchmark, and every session in the study."""

    benchmark: Quotes
    sessions: Days

    @property
    def ends(self) -> int:
        """The last day with a price for the benchmark. Later results are not known yet."""
        return int(self.benchmark.days[-1])

    def change(self, start: int, end: int) -> float:
        i, j = np.searchsorted(self.benchmark.days, (start, end), side="right") - 1
        return float(self.benchmark.close[j] / self.benchmark.close[i] - 1)


def outcomes(share: Share, day: date, market: Market, held: Sequence[int]) -> dict[str, Any]:
    """The stock's and the market's price change over each holding period, or None if unknown."""
    found: dict[str, Any] = {"bought": None}
    for days in held:
        found |= {f"own_{days}": None, f"market_{days}": None, f"stopped_{days}": None}
    quotes, close, sessions = share.quotes, share.adjusted, market.sessions
    after = int(np.searchsorted(sessions, day.toordinal(), side="right"))
    if after == len(sessions):
        return found
    first = int(np.searchsorted(quotes.days, sessions[after], side="left"))
    if first == len(quotes.days) or quotes.days[first] - sessions[after] > _PATIENCE:
        return found  # Nobody could have bought it.
    bought = int(quotes.days[first])
    found["bought"] = date.fromordinal(bought)
    for days in held:
        due = day.toordinal() + days
        end = int(sessions[np.searchsorted(sessions, due, side="right") - 1])
        if due > market.ends or end <= bought:
            continue
        last = int(np.searchsorted(quotes.days, end, side="right")) - 1
        found[f"own_{days}"] = float(close[last] / close[first] - 1)
        found[f"market_{days}"] = market.change(bought, end)
        found[f"stopped_{days}"] = end - int(quotes.days[last]) > _PATIENCE
    return found
