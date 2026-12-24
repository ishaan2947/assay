"""A made-up company for unit tests. Test data only: no real company is described."""

from __future__ import annotations

from typing import Any

from assay.demo import DemoFiler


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
