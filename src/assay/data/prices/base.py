"""What the rest of ASSAY needs from a price source, and nothing more."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

Days = NDArray[np.int32]
Values = NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class RecentTrading:
    """Enough to decide whether a stock is worth drilling."""

    last_session: date
    price: float
    median_dollar_volume: float


@dataclass(frozen=True, slots=True)
class Performance:
    """Return with dividends reinvested, and the last session it covers."""

    total_return: float
    last_session: date


@dataclass(frozen=True, slots=True)
class PriceHistory:
    """Closing prices in today's share units, oldest first.

    ``factor`` turns a share count from any past day into today's units, so a market value is right
    even when the company has split its stock since it last reported how many shares it has.

    ``intact`` is the same closes with dividends and spun-off businesses added back. Falls are
    measured on it, because a company that hands its owners half of itself has not lost them half
    their money.
    """

    days: Days
    close: Values
    factor: Values
    intact: Values

    @classmethod
    def build(
        cls,
        dates: Sequence[date],
        close: Iterable[float],
        factor: Iterable[float] | None = None,
        intact: Iterable[float] | None = None,
    ) -> PriceHistory:
        days = np.array([d.toordinal() for d in dates], dtype=np.int32)
        closes = np.fromiter(close, dtype=np.float64)
        factors = np.ones_like(closes) if factor is None else np.fromiter(factor, dtype=np.float64)
        whole = closes if intact is None else np.fromiter(intact, dtype=np.float64)
        if not (len(days) == len(closes) == len(factors) == len(whole)):
            raise ValueError("dates, closes and factors must line up")
        if len(days) > 1 and not np.all(np.diff(days) > 0):
            raise ValueError("dates must increase")
        return cls(days, closes, factors, whole)

    def __len__(self) -> int:
        return len(self.days)

    @property
    def last_day(self) -> date | None:
        return date.fromordinal(int(self.days[-1])) if len(self.days) else None

    def until(self, day: date) -> PriceHistory:
        """The history as it stood on ``day``."""
        return self._part(slice(int(np.searchsorted(self.days, day.toordinal(), side="right"))))

    def since(self, day: date) -> PriceHistory:
        start = int(np.searchsorted(self.days, day.toordinal(), side="left"))
        return self._part(slice(start, None))

    def _part(self, part: slice) -> PriceHistory:
        return PriceHistory(self.days[part], self.close[part], self.factor[part], self.intact[part])

    def _index(self, day: date, max_age_days: int) -> int | None:
        i = int(np.searchsorted(self.days, day.toordinal(), side="right")) - 1
        if i < 0 or day.toordinal() - int(self.days[i]) > max_age_days:
            return None
        return i

    def close_on(self, day: date, max_age_days: int = 7) -> float | None:
        """The last close at or before ``day``, unless it is stale."""
        i = self._index(day, max_age_days)
        return None if i is None else float(self.close[i])

    def factor_on(self, day: date) -> float:
        """The split factor for a share count dated ``day``."""
        if not len(self.days):
            return 1.0
        i = int(np.searchsorted(self.days, day.toordinal(), side="right")) - 1
        return float(self.factor[max(0, i)])


class PriceProvider(Protocol):
    """A source of prices.

    ``publishable`` states whether its licence lets a price appear on a public page. Free market
    data plans forbid that, so their prices may be used for sums and in the private email, but never
    saved to the public state or shown on the site.
    """

    name: str
    publishable: bool

    def recent(self, tickers: Iterable[str], session: date) -> Mapping[str, RecentTrading]:
        """The latest price and typical trading volume for every ticker the source knows."""
        ...

    def histories(self, tickers: Iterable[str], session: date) -> Mapping[str, PriceHistory]:
        """About five years of closes up to and including ``session``."""
        ...

    def performance(
        self, tickers: Iterable[str], start: date, end: date
    ) -> Mapping[str, Performance]:
        """What each stock returned from the close on ``start`` to its last close by ``end``."""
        ...

    def closes(self, tickers: Iterable[str], session: date) -> Mapping[str, float]:
        """Closing prices exactly on ``session``."""
        ...
