"""Daily bars from Alpaca's free Basic plan.

Limits checked 24 December 2026: 200 requests a minute, history since 2016, and consolidated (SIP)
data once it is 15 minutes old. The terms allow personal use and forbid public display, so
``publishable`` is False and nothing from here reaches the public site.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from itertools import batched
from typing import Any, Literal

import numpy as np

from assay.data.http import PoliteClient, in_parallel
from assay.data.prices.base import Performance, PriceHistory, RecentTrading
from assay.market_calendar import NEW_YORK

BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
_TICKER = re.compile(r"[A-Z]{1,5}([.-][A-Z]{1,2})?")

Adjustment = Literal["raw", "split", "all"]


class AlpacaPrices:
    name = "Alpaca (consolidated tape, end of day)"
    publishable = False

    def __init__(
        self,
        key_id: str,
        secret_key: str,
        *,
        client: PoliteClient | None = None,
        liquidity_window: int = 21,
    ) -> None:
        self._window = liquidity_window
        self._client = client or PoliteClient(
            "alpaca",
            headers={"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret_key},
            per_second=3.0,
            timeout=60,
        )

    def _bars(
        self,
        tickers: Iterable[str],
        start: date,
        end: date,
        *,
        timeframe: str = "1Day",
        adjustment: Adjustment = "split",
        batch: int = 150,
    ) -> dict[str, list[tuple[date, float, float]]]:
        """Date, close and volume for each ticker. Unknown tickers are simply absent."""
        # SEC writes share classes as BRK-B and Alpaca as BRK.B.
        wanted = {t.replace("-", "."): t for t in tickers if _TICKER.fullmatch(t)}
        out: dict[str, list[tuple[date, float, float]]] = defaultdict(list)

        def fetch(symbols: Sequence[str]) -> list[tuple[str, dict[str, Any]]]:
            params: dict[str, Any] = {
                "symbols": ",".join(symbols),
                "timeframe": timeframe,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "adjustment": adjustment,
                "feed": "sip",
                "limit": 10_000,
            }
            rows: list[tuple[str, dict[str, Any]]] = []
            while True:
                page = self._client.get_json(BARS_URL, params)
                for symbol, bars in (page.get("bars") or {}).items():
                    rows.extend((symbol, bar) for bar in bars)
                token = page.get("next_page_token")
                if not token:
                    return rows
                params["page_token"] = token

        batches = [tuple(chunk) for chunk in batched(sorted(wanted), batch, strict=False)]
        for rows in in_parallel(fetch, batches, workers=4):
            for symbol, bar in rows:
                day = datetime.fromisoformat(bar["t"]).astimezone(NEW_YORK).date()
                out[wanted[symbol]].append((day, float(bar["c"]), float(bar["v"])))
        return out

    def recent(self, tickers: Iterable[str], session: date) -> Mapping[str, RecentTrading]:
        start = session - timedelta(days=round(self._window * 1.6) + 5)
        bars = self._bars(tickers, start, session)
        out = {}
        for ticker, rows in bars.items():
            window = rows[-self._window :]
            day, price, _ = window[-1]
            dollars = float(np.median([close * volume for _, close, volume in window]))
            # Sessions with no trades have no bar at all, so a short window means thin trading.
            if len(window) >= self._window * 0.9:
                out[ticker] = RecentTrading(day, price, dollars)
        return out

    def histories(self, tickers: Iterable[str], session: date) -> Mapping[str, PriceHistory]:
        wanted = list(tickers)
        daily_from = session - timedelta(days=400)
        weekly_from = session - timedelta(days=round(365.25 * 5) + 14)
        daily = self._bars(wanted, daily_from, session, batch=36)
        intact = self._bars(wanted, daily_from, session, adjustment="all", batch=36)
        weekly = self._bars(wanted, weekly_from, session, timeframe="1Week", batch=38)
        raw = self._bars(
            wanted, weekly_from, session, timeframe="1Week", adjustment="raw", batch=38
        )
        out = {}
        for ticker, rows in daily.items():
            unadjusted = {day: close for day, close, _ in raw.get(ticker, [])}
            factors = {
                day: unadjusted[day] / close
                for day, close, _ in weekly.get(ticker, [])
                if day in unadjusted and close > 0
            }
            first_daily = rows[0][0]
            # A weekly bar is dated by its Monday but holds Friday's close.
            older = [
                (day + timedelta(days=4), close, factors.get(day, 1.0))
                for day, close, _ in weekly.get(ticker, [])
                if day + timedelta(days=4) < first_daily
            ]
            weeks = sorted(factors)
            whole = {day: close for day, close, _ in intact.get(ticker, [])}
            merged = [(*week, week[1]) for week in older]
            for day, close, _ in rows:
                if day not in whole:
                    continue  # Without the second figure, a spin-off could pass for a crash.
                i = bisect_right(weeks, day) - 1
                merged.append((day, close, factors[weeks[i]] if i >= 0 else 1.0, whole[day]))
            days, closes, shares, wholes = zip(*merged, strict=True)
            out[ticker] = PriceHistory.build(days, closes, shares, wholes)
        return out

    def performance(
        self, tickers: Iterable[str], start: date, end: date
    ) -> Mapping[str, Performance]:
        bars = self._bars(tickers, start, end, adjustment="all")
        return {
            ticker: Performance(rows[-1][1] / rows[0][1] - 1, rows[-1][0])
            for ticker, rows in bars.items()
            if rows[0][0] == start and rows[0][1] > 0
        }

    def closes(self, tickers: Iterable[str], session: date) -> Mapping[str, float]:
        bars = self._bars(tickers, session, session, adjustment="raw")
        return {ticker: rows[-1][1] for ticker, rows in bars.items() if rows[-1][0] == session}
