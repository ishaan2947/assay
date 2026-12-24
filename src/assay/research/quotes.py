"""One share's closing prices, cleaned up and put into one unit so that years can be compared.

The tape gives prices as they were printed, with gaps, the odd slip, and no word about splits. Every
doubt here is settled against ASSAY: a fall that cannot be explained is a loss, and a jump that
cannot be explained is not a gain.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

import numpy as np
from numpy.typing import NDArray

from assay.data.concepts import DILUTED_SHARES, SHARES_OUTSTANDING
from assay.data.edgar import Company
from assay.data.facts import FactBook
from assay.data.prices import PriceHistory

Days = NDArray[np.int32]
Values = NDArray[np.float64]
Counts = Sequence[tuple[int, float]]  # When a share count was reported, and what it was.

_RATIOS = (1.25, 1.5, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 35, 40, 50, 60, 75, 100)
_SPLITS = tuple(r for ratio in _RATIOS for r in (float(ratio), 1 / ratio))
_BIG_MOVE = (0.85, 1.2)
#: A gap this many sessions long is bridged with the last price. A longer one stays a gap.
_BRIDGE = 10
_SPIN_OFF = "2.01"  # The 8-K item for a completed acquisition or disposal.


@dataclass(frozen=True, slots=True)
class Quotes:
    """Closes as they were printed on the days the tape has one."""

    days: Days
    close: Values

    def without_slips(self) -> Quotes:
        """Drop a price that jumps away from both its neighbours when they agree with each other."""
        if len(self.close) < 3:
            return self
        before, here, after = self.close[:-2], self.close[1:-1], self.close[2:]
        agree = np.abs(np.log(after / before)) < 0.1
        astray = np.minimum(np.abs(np.log(here / before)), np.abs(np.log(here / after))) > 0.35
        keep = np.concatenate(([True], ~(agree & astray), [True]))
        return Quotes(self.days[keep], self.close[keep])


@dataclass(frozen=True, slots=True)
class Splits:
    """What it takes to put every close into the units of the last one."""

    factor: Values
    doubts: tuple[int, ...] = ()  # Moves as large as a split that no report settles either way.


def _counts(book: FactBook, tag: str, until: int) -> Counts:
    """The latest share count in each report, dated by the report.

    Accounts restate old share counts for a split as soon as it happens, so what matters is when a
    figure was published rather than which day it describes.
    """
    newest: dict[int, tuple[date, float]] = {}
    for fact in book.facts.get(tag, ()):
        filed = fact.filed.toordinal()
        if filed <= until and fact.value > 0 and fact.end >= newest.get(filed, (date.min, 0))[0]:
            newest[filed] = (fact.end, fact.value)
    return [(filed, value) for filed, (_, value) in sorted(newest.items())]


def share_counts(book: FactBook, until: int) -> list[Counts]:
    counts = (_counts(book, tag, until) for tag in (*SHARES_OUTSTANDING, *DILUTED_SHARES))
    return [found for found in counts if found]


def find_splits(quotes: Quotes, reports: Sequence[Counts]) -> Splits:
    """Tell splits from real moves by asking whether the share count changed to match.

    A halved price alone may be a disaster. It is a split only if some count of the company's shares
    also doubled between the report before it and the report after.
    """
    factor = np.ones_like(quotes.close)
    doubts = []
    moves = quotes.close[1:] / quotes.close[:-1]
    low, high = _BIG_MOVE
    for i in np.flatnonzero((moves < low) | (moves > high)):
        move, day = float(moves[i]), int(quotes.days[i + 1])
        ratio, settled = _explain(move, day, reports)
        if ratio is None and not settled and _looks_like_a_split(move):
            doubts.append(int(i) + 1)
            if move > 1:
                ratio = 1 / move  # Shares merged and no more was heard, so nobody was enriched.
        if ratio is not None:
            factor[: i + 1] *= ratio
    return Splits(factor, tuple(doubts))


def _looks_like_a_split(move: float) -> bool:
    return abs(math.log(move)) > 0.35 and min(abs(math.log(move * r)) for r in _SPLITS) < 0.06


def _explain(move: float, day: int, reports: Sequence[Counts]) -> tuple[float | None, bool]:
    """The split behind a move if there was one, and whether any report could have shown it."""
    settled = False
    for counts in reports:
        before = [n for filed, n in counts if filed < day]
        after = [n for filed, n in counts if filed >= day]
        if not before or not after:
            continue
        settled = True
        grew = after[0] / before[-1]
        best = min(_SPLITS, key=lambda r: abs(math.log(move * r)) + abs(math.log(grew / r)))
        if abs(math.log(move * best)) < 0.14 and abs(math.log(grew / best)) < 0.12:
            return best, True
    return None, settled


@dataclass(slots=True)
class Share:
    """One share's prices over its whole life, ready for the same sums the nightly run does."""

    quotes: Quotes
    splits: Splits
    sessions: Days  # Every trading session there was.
    spun_off: Days = field(default_factory=lambda: np.array([], dtype=np.int32))

    @property
    def adjusted(self) -> Values:
        """Closes in the units of the last one."""
        return self.quotes.close / self.splits.factor

    def history(self) -> PriceHistory:
        """A close for every session, bridging the days on which the tape has no price."""
        days = self.quotes.days
        inside = self.sessions[(self.sessions >= days[0]) & (self.sessions <= days[-1])]
        source = np.searchsorted(days, inside, side="right") - 1
        age = np.arange(len(inside)) - np.searchsorted(inside, days[source], side="left")
        keep = age <= _BRIDGE
        inside, source = inside[keep], source[keep]
        close = self.adjusted
        return PriceHistory(
            inside, close[source], self.splits.factor[source], self._intact(close)[source]
        )

    def _intact(self, close: Values) -> Values:
        """Closes with spun-off businesses added back, so that parting with one is not a fall.

        A one-day drop counts as a spin-off when the company reported completing a disposal within
        days of it. That can also hide a real drop, which costs a stock its dislocation score.
        """
        kept = np.ones_like(close)
        if len(self.spun_off):
            moves = close[1:] / close[:-1]
            for i in np.flatnonzero(moves < 0.9):
                gap = self.spun_off - int(self.quotes.days[i + 1])
                if np.any((gap >= -4) & (gap <= 9)):
                    kept[: i + 1] *= moves[i]
        return np.asarray(close * kept, dtype=np.float64)

    def usable_from(self, day: int) -> int:
        """The first day whose prices can be compared with those on ``day``."""
        cuts = [int(self.quotes.days[i]) for i in self.splits.doubts]
        return max((cut for cut in cuts if cut <= day), default=int(self.quotes.days[0]))


def disposals(company: Company) -> Days:
    """The days on which a company reported completing an acquisition or a disposal."""
    days = [
        f.filed.toordinal()
        for f in company.filings
        if f.form.startswith("8-K") and _SPIN_OFF in f.items
    ]
    return np.array(sorted(days), dtype=np.int32)
