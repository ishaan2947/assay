"""Insider dealing from SEC Form 4.

Only open-market trades count: code P (bought) and code S (sold), paid for in cash. Grants, option
exercises, gifts and tax withholding say nothing about what an insider thinks the stock is worth.
Purchases made under a pre-arranged 10b5-1 plan were decided earlier, so they are ignored too.
"""

from __future__ import annotations

import re
import statistics
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any, Literal

_XML = re.compile(rb"<XML>\s*(.*?)\s*</XML>", re.DOTALL | re.IGNORECASE)
_SENIOR = re.compile(
    r"\b(ceo|cfo|chief\s+executive|chief\s+financial|principal\s+(executive|financial)"
    r"|president|chair(man|woman|person)?)\b",
    re.IGNORECASE,
)
_JUNIOR = re.compile(r"\b(vice[\s-]+(president|chair\w*)|vp|division|regional)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Trade:
    """One insider's open-market purchase or sale."""

    issuer: int
    owner: int
    owner_name: str
    senior: bool
    side: Literal["buy", "sell"]
    traded: date
    filed: date
    shares: float
    price: float
    held_after: float | None
    accession: str
    amended: bool = False  # Comes from a corrected filing.

    @property
    def dollars(self) -> float:
        return self.shares * self.price

    def to_json(self) -> dict[str, Any]:
        row = asdict(self)
        return row | {"traded": self.traded.isoformat(), "filed": self.filed.isoformat()}

    @classmethod
    def from_json(cls, row: dict[str, Any]) -> Trade:
        dates = {key: date.fromisoformat(row[key]) for key in ("traded", "filed")}
        values: dict[str, Any] = {**row, **dates}
        return cls(**values)


def is_senior(title: str) -> bool:
    """Whether a job title is the chief executive, finance chief, president or chair."""
    return bool(_SENIOR.search(title)) and not _JUNIOR.search(title)


def _text(node: ET.Element | None, path: str) -> str:
    found = node.find(path) if node is not None else None
    return (found.text or "").strip() if found is not None else ""


def _number(node: ET.Element, path: str) -> float | None:
    raw = _text(node, path).replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _flag(text: str) -> bool:
    return text.strip().lower() in ("1", "true")


def parse_form4(submission: bytes, filed: date, accession: str) -> list[Trade]:
    """Open-market trades in a Form 4, given the filing as EDGAR stores it."""
    wrapped = _XML.search(submission)
    # Form 4 files never declare a document type, so anything that does is refused unread.
    body = wrapped.group(1) if wrapped else submission
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise ValueError(f"{accession}: unexpected document type declaration")
    root = ET.fromstring(body)  # noqa: S314 - entity declarations are refused above
    form = _text(root, "documentType")
    if form not in ("4", "4/A"):
        return []
    planned = _flag(_text(root, "aff10b5One"))
    issuer = int(_text(root, "issuer/issuerCik"))
    owners = root.findall("reportingOwner")
    if not owners:
        return []
    # Joint filings describe one trade by one group, so it is credited once, to the first owner.
    lead = owners[0]
    title = _text(lead, "reportingOwnerRelationship/officerTitle")
    trades = []
    for row in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _text(row, "transactionCoding/transactionCode")
        if code not in ("P", "S") or (planned and code == "P"):
            continue
        amounts = "transactionAmounts"
        shares = _number(row, f"{amounts}/transactionShares/value")
        price = _number(row, f"{amounts}/transactionPricePerShare/value")
        when = _text(row, "transactionDate/value")[:10]
        if not shares or not price or shares <= 0 or price <= 0 or not when:
            continue
        trades.append(
            Trade(
                issuer=issuer,
                owner=int(_text(lead, "reportingOwnerId/rptOwnerCik") or 0),
                owner_name=_text(lead, "reportingOwnerId/rptOwnerName"),
                senior=is_senior(title),
                side="buy" if code == "P" else "sell",
                traded=date.fromisoformat(when),
                filed=filed,
                shares=shares,
                price=price,
                held_after=_number(
                    row, "postTransactionAmounts/sharesOwnedFollowingTransaction/value"
                ),
                accession=accession,
                amended=form == "4/A",
            )
        )
    return trades


@dataclass(frozen=True, slots=True)
class InsiderActivity:
    """What insiders did over a window, seen from its last day."""

    buyers: int
    senior_buyers: int
    bought: float
    sold: float
    median_stake_increase: float | None
    accessions: tuple[str, ...]


def _settle_amendments(trades: Iterable[Trade]) -> list[Trade]:
    """Where a filing was corrected, keep whichever version flatters the stock least.

    A correction may restate every trade or only the wrong ones, and the two cannot be told apart.
    """
    groups: dict[tuple[int, str, date], dict[str, list[Trade]]] = {}
    for trade in trades:
        filings = groups.setdefault((trade.owner, trade.side, trade.traded), {})
        filings.setdefault(trade.accession, []).append(trade)
    out: list[Trade] = []
    for (_, side, _), filings in groups.items():
        versions = list(filings.values())
        if any(t.amended for version in versions for t in version):
            worst = min if side == "buy" else max
            versions = [worst(versions, key=lambda version: sum(t.dollars for t in version))]
        out.extend(t for version in versions for t in version)
    return out


def summarise(trades: Iterable[Trade], day: date, window_days: int) -> InsiderActivity:
    """Open-market activity filed and traded in the ``window_days`` up to ``day``."""
    since = day - timedelta(days=window_days)
    recent = _settle_amendments(t for t in trades if since < t.traded <= day and t.filed <= day)
    # A fund and its manager often report one purchase twice, so identical purchases count once.
    # Identical sales by different people all count, because that can only lower the score.
    seen = {
        (t.owner if t.side == "sell" else 0, t.side, t.traded, t.shares, t.price): t
        for t in reversed(recent)
    }
    buys = [t for t in seen.values() if t.side == "buy"]
    by_owner: dict[int, list[Trade]] = {}
    for trade in buys:
        by_owner.setdefault(trade.owner, []).append(trade)
    increases = []
    for mine in by_owner.values():
        after = max((t.held_after for t in mine if t.held_after), default=None)
        bought = sum(t.shares for t in mine)
        if after:
            before = after - bought
            increases.append(bought / before if before > 0 else 1.0)
    return InsiderActivity(
        buyers=len(by_owner),
        senior_buyers=sum(any(t.senior for t in mine) for mine in by_owner.values()),
        bought=sum(t.dollars for t in buys),
        sold=sum(t.dollars for t in seen.values() if t.side == "sell"),
        median_stake_increase=statistics.median(increases) if increases else None,
        accessions=tuple(sorted({t.accession for t in buys})),
    )
