"""Closing prices the SEC publishes itself, inside its fails-to-deliver files.

Twice a month the SEC lists every stock with undelivered shares, and each row includes the previous
day's closing price. For liquid stocks that is almost every day, going back years, including
companies that no longer exist. It is a government publication, so it may be shown and shared
freely. The catch is that it arrives two to six weeks late, so it can audit but not lead.
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from urllib.parse import urljoin

import polars as pl

from assay.data.http import PoliteClient
from assay.data.prices.base import Performance, PriceHistory, RecentTrading
from assay.market_calendar import previous_session

PAGE = "https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data"
_LINK = re.compile(r'href="([^"]*/(cnsfails\d{6}[ab])(?:_\d+)?\.zip)"')

#: Ratios companies actually split by.
_SPLITS = (1.25, 1.5, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40, 50)


def file_name(day: date) -> str:
    """The file that covers settlements on ``day``."""
    return f"cnsfails{day:%Y%m}{'a' if day.day <= 15 else 'b'}"


def published(client: PoliteClient) -> dict[str, str]:
    """Where each file can be found, by name.

    The SEC has kept these files in five folders over the years and misspelt a few of their names,
    so its own page is asked where they are.
    """
    links = _LINK.findall(client.get_text(PAGE))
    return {name: urljoin(PAGE, href) for href, name in reversed(links)}


def read(archive: bytes) -> pl.DataFrame:
    """The day, CUSIP, ticker and closing price of every row that has a price."""
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        text = bundle.read(bundle.namelist()[0]).decode("latin-1")
    parts = pl.col("line").str.split("|")

    def field_at(index: int) -> pl.Expr:
        return parts.list.get(index, null_on_oob=True).str.strip_chars()

    rows = (
        pl.DataFrame({"line": text.splitlines()[1:]}, schema={"line": pl.String})
        .select(
            settled=field_at(0).str.to_date("%Y%m%d", strict=False),
            cusip=field_at(1),
            ticker=field_at(2).str.to_uppercase(),
            # Issuer names can contain the separator, so the price is counted from the far end. A
            # lone "." means the SEC had no price.
            close=field_at(-1).cast(pl.Float64, strict=False),
        )
        .drop_nulls()
        .filter(pl.col("close") > 0, pl.col("ticker") != "")
    )
    # The price is the close of the session before settlement.
    before = {day: previous_session(day) for day in rows["settled"].unique()}
    day = pl.col("settled").replace_strict(before, return_dtype=pl.Date)
    return rows.select(day.alias("day"), "cusip", "ticker", "close")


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

    def add(self, archive: bytes) -> None:
        for day, _, ticker, close in read(archive).iter_rows():
            self.quotes[ticker][day] = close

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
