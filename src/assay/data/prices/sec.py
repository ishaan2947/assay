"""Closing prices the SEC publishes itself, inside its fails-to-deliver files.

Twice a month the SEC lists every stock with undelivered shares, and each row includes the previous
day's closing price. For liquid stocks that is almost every day, going back years, including
companies that no longer exist. It is a government publication, so it may be shown and shared
freely. The catch is that it arrives two to six weeks late, so it can audit but not lead.
"""

from __future__ import annotations

import io
import math
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from assay.data.http import NotFoundError, PoliteClient
from assay.data.prices.base import Performance, PriceHistory, RecentTrading
from assay.market_calendar import previous_session

FILES_URL = "https://www.sec.gov/files/data/fails-deliver-data"

#: Ratios companies actually split by.
_SPLITS = (1.25, 1.5, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40, 50)

Quote = tuple[str, date, float]


def file_name(day: date) -> str:
    """The file that covers settlements on ``day``."""
    return f"cnsfails{day:%Y%m}{'a' if day.day <= 15 else 'b'}"


def parse(archive: bytes) -> Iterator[Quote]:
    """Ticker, day and closing price from one zipped file."""
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        text = bundle.read(bundle.namelist()[0]).decode("latin-1")
    for line in text.splitlines()[1:]:
        # Issuer names can contain the separator, so read from both ends.
        parts = line.split("|")
        if len(parts) < 6:
            continue
        settled, ticker, price = parts[0], parts[2], parts[-1]
        try:
            day = datetime.strptime(settled, "%Y%m%d").date()  # noqa: DTZ007 - a plain date
            close = float(price)
        except ValueError:
            continue  # A lone "." means the SEC had no price.
        if close > 0 and ticker:
            # The price is the close of the session before settlement.
            yield ticker.strip().upper(), previous_session(day), close


def split_factors(
    days: Sequence[date], raw: Sequence[float], shares: Sequence[tuple[date, float]]
) -> list[float]:
    """Factors that undo stock splits, found where price and share count agree on one.

    A halved price alone may be a disaster rather than a split. It is only treated as a split when
    the company's own share count also doubled between the reports either side of it.
    """
    factors = [1.0] * len(raw)
    running = 1.0
    for i in range(len(raw) - 1, 0, -1):
        factors[i] = running
        move = raw[i] / raw[i - 1]
        if move < 0.85 or move > 1.2:
            before = [n for d, n in shares if d < days[i]]
            after = [n for d, n in shares if d >= days[i]]
            if before and after:
                grew = after[0] / before[-1]
                best = min(
                    (r for s in _SPLITS for r in (float(s), 1 / s)),
                    key=lambda r: abs(math.log(move * r)) + abs(math.log(grew / r)),
                )
                if abs(math.log(move * best)) < 0.14 and abs(math.log(grew / best)) < 0.12:
                    running *= best
    if factors:
        factors[0] = running
    return factors


@dataclass(slots=True)
class SecPrices:
    """A price source built from the SEC's own files."""

    name: str = "SEC fails-to-deliver files (public domain)"
    publishable: bool = True
    quotes: dict[str, dict[date, float]] = field(default_factory=lambda: defaultdict(dict))
    shares: dict[str, list[tuple[date, float]]] = field(default_factory=dict)

    def add(self, archive: bytes) -> int:
        count = 0
        for ticker, day, close in parse(archive):
            self.quotes[ticker][day] = close
            count += 1
        return count

    def history(self, ticker: str) -> PriceHistory | None:
        quotes = self.quotes.get(ticker) or self.quotes.get(ticker.replace("-", ""))
        if not quotes:
            return None
        days = sorted(quotes)
        raw = [quotes[d] for d in days]
        factors = split_factors(days, raw, self.shares.get(ticker, []))
        return PriceHistory.build(days, (p / f for p, f in zip(raw, factors, strict=True)), factors)

    def recent(self, tickers: Iterable[str], session: date) -> Mapping[str, RecentTrading]:
        """Latest prices. These files carry no volume, so liquidity is left as not-a-number."""
        out = {}
        for ticker in tickers:
            history = self.history(ticker)
            seen = history.until(session) if history else None
            if seen is not None and seen.last_day is not None:
                out[ticker] = RecentTrading(seen.last_day, float(seen.close[-1]), math.nan)
        return out

    def histories(self, tickers: Iterable[str], session: date) -> Mapping[str, PriceHistory]:
        start = session - timedelta(days=round(365.25 * 5) + 14)
        found = {t: self.history(t) for t in tickers}
        return {t: h.until(session).since(start) for t, h in found.items() if h is not None}

    def performance(
        self, tickers: Iterable[str], start: date, end: date
    ) -> Mapping[str, Performance]:
        """Price change only: these files do not include dividends."""
        out = {}
        for ticker in tickers:
            history = self.history(ticker)
            seen = history.until(end) if history else None
            first = seen.close_on(start) if seen else None
            if seen is not None and seen.last_day is not None and first:
                out[ticker] = Performance(float(seen.close[-1]) / first - 1, seen.last_day)
        return out

    def closes(self, tickers: Iterable[str], session: date) -> Mapping[str, float]:
        out = {}
        for ticker in tickers:
            quotes = self.quotes.get(ticker) or self.quotes.get(ticker.replace("-", "")) or {}
            if session in quotes:
                out[ticker] = quotes[session]
        return out


def download(client: PoliteClient, day: date) -> bytes | None:
    """The file covering ``day``, or None if the SEC has not published it yet."""
    try:
        return client.get_bytes(f"{FILES_URL}/{file_name(day)}.zip")
    except NotFoundError:
        return None
