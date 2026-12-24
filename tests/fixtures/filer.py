"""A made-up company that files the way real ones do. Test data only: no real company is described.

Quarterly reports state the quarter and the year to date for income, but only the year to date for
cash flow. Annual reports state the full year and never the fourth quarter on its own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

QUARTER_ENDS = ((3, 31), (6, 30), (9, 30), (12, 31))


@dataclass
class DemoFiler:
    """Builds SEC-shaped "company facts" from a known truth, so results can be checked exactly."""

    first_year: int = 2018
    years: int = 6
    cik: int = 1
    name: str = "Demo Test Data Inc"
    #: Measure tag -> value for the n-th quarter, counting from zero.
    flows: dict[str, Callable[[int], float]] = field(default_factory=dict)
    balances: dict[str, Callable[[int], float]] = field(default_factory=dict)
    averages: dict[str, Callable[[int], float]] = field(default_factory=dict)
    cash_flow_tags: frozenset[str] = frozenset(
        {
            "NetCashProvidedByUsedInOperatingActivities",
            "PaymentsToAcquirePropertyPlantAndEquipment",
            "DepreciationDepletionAndAmortization",
        }
    )

    def quarter_end(self, n: int) -> date:
        month, day = QUARTER_ENDS[n % 4]
        return date(self.first_year + n // 4, month, day)

    def quarter_start(self, n: int) -> date:
        return self.quarter_end(n - 1) + timedelta(days=1) if n % 4 else self.year_start(n)

    def year_start(self, n: int) -> date:
        return date(self.first_year + n // 4, 1, 1)

    def filed(self, n: int) -> date:
        return self.quarter_end(n) + timedelta(days=55 if n % 4 == 3 else 35)

    @property
    def quarters(self) -> int:
        return self.years * 4

    def payload(self) -> dict[str, Any]:
        gaap: dict[str, Any] = {}
        dei: dict[str, Any] = {}

        def add(where: dict[str, Any], tag: str, unit: str, row: dict[str, Any], n: int) -> None:
            form = "10-K" if n % 4 == 3 else "10-Q"
            row |= {"form": form, "filed": self.filed(n).isoformat(), "accn": f"demo-{n}"}
            where.setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append(row)

        for n in range(self.quarters):
            end = self.quarter_end(n).isoformat()
            year_start = self.year_start(n).isoformat()
            for tag, value in self.flows.items():
                to_date = sum(value(i) for i in range(n - n % 4, n + 1))
                add(gaap, tag, "USD", {"start": year_start, "end": end, "val": to_date}, n)
                standalone = tag not in self.cash_flow_tags and n % 4 in (1, 2)
                if standalone:
                    start = self.quarter_start(n).isoformat()
                    add(gaap, tag, "USD", {"start": start, "end": end, "val": value(n)}, n)
            for tag, value in self.averages.items():
                start = year_start if n % 4 == 3 else self.quarter_start(n).isoformat()
                add(gaap, tag, "shares", {"start": start, "end": end, "val": value(n)}, n)
            for tag, value in self.balances.items():
                if tag == "EntityCommonStockSharesOutstanding":
                    cover = (self.filed(n) - timedelta(days=5)).isoformat()
                    add(dei, tag, "shares", {"end": cover, "val": value(n)}, n)
                else:
                    add(gaap, tag, "USD", {"end": end, "val": value(n)}, n)
        return {
            "cik": self.cik,
            "entityName": self.name,
            "facts": {"us-gaap": gaap, "dei": dei},
        }


def steady_grower(**changes: Any) -> DemoFiler:
    """Revenue up 2% a quarter, 20% operating margin, and more cash than debt."""

    def revenue(n: int) -> float:
        return 1_000e6 * 1.02**n

    filer = DemoFiler(
        flows={
            "RevenueFromContractWithCustomerExcludingAssessedTax": revenue,
            "OperatingIncomeLoss": lambda n: 0.20 * revenue(n),
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItems"
            "NoncontrollingInterest": lambda n: 0.19 * revenue(n),
            "IncomeTaxExpenseBenefit": lambda n: 0.04 * revenue(n),
            "NetIncomeLoss": lambda n: 0.15 * revenue(n),
            "NetCashProvidedByUsedInOperatingActivities": lambda n: 0.21 * revenue(n),
            "PaymentsToAcquirePropertyPlantAndEquipment": lambda n: 0.04 * revenue(n),
            "DepreciationDepletionAndAmortization": lambda n: 0.03 * revenue(n),
            "InterestExpense": lambda n: 0.01 * revenue(n),
        },
        balances={
            "CashAndCashEquivalentsAtCarryingValue": lambda n: 900e6 + 10e6 * n,
            "LongTermDebtCurrent": lambda _: 50e6,
            "LongTermDebtNoncurrent": lambda _: 600e6,
            "StockholdersEquity": lambda n: 2_000e6 + 50e6 * n,
            "Liabilities": lambda _: 1_500e6,
            "Assets": lambda n: 3_500e6 + 50e6 * n,
            "EntityCommonStockSharesOutstanding": lambda n: 100e6 - 0.2e6 * n,
        },
        averages={"WeightedAverageNumberOfDilutedSharesOutstanding": lambda n: 101e6 - 0.2e6 * n},
    )
    for name, value in changes.items():
        setattr(filer, name, value)
    return filer
