"""The honest ledger: an append-only, hash-chained record of every strike and how it turned out.

Each line carries the hash of the line before it, so removing or editing an old entry breaks every
entry after it. Results are appended as new lines. Nothing is ever rewritten.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal, Self

GENESIS = "0" * 64
Mode = Literal["shadow", "live"]
Kind = Literal["strike", "close", "mark"]


class LedgerError(RuntimeError):
    """The ledger does not add up, so nothing may be built on it."""


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Strike:
    """A stock that cleared every test on a given session."""

    id: str
    session: date
    ticker: str
    cik: int
    name: str
    grade: float
    mode: Mode
    layers: dict[str, float]
    reason: str


@dataclass(frozen=True, slots=True)
class Mark:
    """How a strike had done against the benchmark, a fixed number of days later."""

    strike_id: str
    days: int
    measured_on: date
    stock_return: float
    benchmark_return: float
    stopped_trading: date | None = None  # Set when the stock left the exchange before then.

    @property
    def excess(self) -> float:
        return self.stock_return - self.benchmark_return


@dataclass(frozen=True, slots=True)
class PublicClose:
    """A closing price the SEC itself has published, which is therefore free to show."""

    strike_id: str
    symbol: str
    on: date
    price: float
    source: str


@dataclass(slots=True)
class Ledger:
    entries: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a ledger, refusing one whose chain is broken."""
        if not path.exists():
            return cls()
        lines = path.read_text(encoding="utf-8").splitlines()
        ledger = cls([json.loads(line) for line in lines if line.strip()])
        ledger.verify()
        return ledger

    def verify(self) -> None:
        previous = GENESIS
        for number, entry in enumerate(self.entries, start=1):
            body = {k: v for k, v in entry.items() if k != "hash"}
            if entry.get("seq") != number:
                raise LedgerError(f"entry {number} is out of sequence")
            if entry.get("prev") != previous:
                raise LedgerError(f"entry {number} does not follow the entry before it")
            if entry.get("hash") != _digest(body):
                raise LedgerError(f"entry {number} was changed after it was written")
            previous = entry["hash"]

    def save(self, path: Path) -> None:
        """Write the ledger, refusing to drop or alter anything already on disk."""
        self.verify()
        text = "".join(f"{line}\n" for line in self.lines())
        if path.exists() and not text.startswith(path.read_text(encoding="utf-8")):
            raise LedgerError("refusing to rewrite history: the ledger is append-only")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def lines(self) -> Iterator[str]:
        """Every entry exactly as it is stored and hashed."""
        return (_canonical(entry) for entry in self.entries)

    @property
    def head(self) -> str:
        return str(self.entries[-1]["hash"]) if self.entries else GENESIS

    def _append(self, kind: Kind, payload: dict[str, Any]) -> None:
        body = {"seq": len(self.entries) + 1, "kind": kind, "prev": self.head, **payload}
        self.entries.append({**body, "hash": _digest(body)})

    def _of(self, kind: Kind) -> Iterator[dict[str, Any]]:
        return (entry for entry in self.entries if entry["kind"] == kind)

    # Strikes

    def strikes(self) -> list[Strike]:
        return [
            Strike(
                id=e["id"],
                session=date.fromisoformat(e["session"]),
                ticker=e["ticker"],
                cik=e["cik"],
                name=e["name"],
                grade=e["grade"],
                mode=e["mode"],
                layers=e["layers"],
                reason=e["reason"],
            )
            for e in self._of("strike")
        ]

    def open_strike(self, ticker: str, on: date, mode: Mode, cooldown_days: int) -> Strike | None:
        """The strike already covering ``ticker``, if one is still inside its cooldown."""
        for strike in reversed(self.strikes()):
            age = on - strike.session
            same = strike.ticker == ticker and strike.mode == mode
            if same and timedelta(0) <= age < timedelta(days=cooldown_days):
                return strike
        return None

    def record_strike(self, strike: Strike, cooldown_days: int) -> Strike:
        """Log a strike once. Repeats inside the cooldown return the original entry."""
        existing = self.open_strike(strike.ticker, strike.session, strike.mode, cooldown_days)
        if existing:
            return existing
        self._append(
            "strike",
            {
                "id": strike.id,
                "session": strike.session.isoformat(),
                "ticker": strike.ticker,
                "cik": strike.cik,
                "name": strike.name,
                "grade": strike.grade,
                "mode": strike.mode,
                "layers": strike.layers,
                "reason": strike.reason,
            },
        )
        return strike

    # Results

    def marks(self) -> list[Mark]:
        return [
            Mark(
                strike_id=e["strike"],
                days=e["days"],
                measured_on=date.fromisoformat(e["measured_on"]),
                stock_return=e["stock_return"],
                benchmark_return=e["benchmark_return"],
                stopped_trading=(
                    date.fromisoformat(e["stopped_trading"]) if e["stopped_trading"] else None
                ),
            )
            for e in self._of("mark")
        ]

    def due_marks(self, today: date, horizons: list[int]) -> list[tuple[Strike, int, date]]:
        """Every result that should exist by ``today`` and does not yet."""
        done = {(m.strike_id, m.days) for m in self.marks()}
        return [
            (strike, days, due)
            for strike in self.strikes()
            for days in horizons
            if (due := strike.session + timedelta(days=days)) <= today
            and (strike.id, days) not in done
        ]

    def record_mark(self, mark: Mark) -> bool:
        if any((m.strike_id, m.days) == (mark.strike_id, mark.days) for m in self.marks()):
            return False
        if all(s.id != mark.strike_id for s in self.strikes()):
            raise LedgerError(f"cannot grade {mark.strike_id}: no such strike")
        self._append(
            "mark",
            {
                "strike": mark.strike_id,
                "days": mark.days,
                "measured_on": mark.measured_on.isoformat(),
                "stock_return": round(mark.stock_return, 4),
                "benchmark_return": round(mark.benchmark_return, 4),
                "stopped_trading": (
                    mark.stopped_trading.isoformat() if mark.stopped_trading else None
                ),
            },
        )
        return True

    def closes(self) -> list[PublicClose]:
        return [
            PublicClose(
                strike_id=e["strike"],
                symbol=e["symbol"],
                on=date.fromisoformat(e["on"]),
                price=e["price"],
                source=e["source"],
            )
            for e in self._of("close")
        ]

    def record_close(self, close: PublicClose) -> bool:
        key = (close.strike_id, close.symbol, close.on)
        if any((c.strike_id, c.symbol, c.on) == key for c in self.closes()):
            return False
        self._append(
            "close",
            {
                "strike": close.strike_id,
                "symbol": close.symbol,
                "on": close.on.isoformat(),
                "price": close.price,
                "source": close.source,
            },
        )
        return True
