"""Which XBRL tags mean what.

Companies choose their own tags, and the taxonomy itself changes. Each measure lists the tags that
can supply it, best first. Tags are never mixed inside one calculation: a quarter worked out by
subtracting two year-to-date figures always takes both figures from the same tag.
"""

from __future__ import annotations

from typing import Final

#: Amounts that build up over a period: a quarter, or a year.
FLOWS: Final[dict[str, tuple[str, ...]]] = {
    "revenue": (
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "SalesRevenueServicesNet",
    ),
    "operating_income": ("OperatingIncomeLoss",),
    "pretax_income": (
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic",
    ),
    "income_tax": ("IncomeTaxExpenseBenefit",),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "operating_cash_flow": (
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ),
    "capex": (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
        "PaymentsToAcquireOtherPropertyPlantAndEquipment",
        "PaymentsForCapitalImprovements",
        "PaymentsToAcquireOilAndGasPropertyAndEquipment",
    ),
    "depreciation": (
        "DepreciationDepletionAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
        "DepreciationAndAmortization",
        "Depreciation",
    ),
    "interest_expense": (
        "InterestExpense",
        "InterestExpenseNonoperating",
        "InterestExpenseDebt",
        "InterestIncomeExpenseNonoperatingNet",
    ),
    "one_off_gains": (
        "GainLossOnSaleOfBusiness",
        "GainLossOnDispositionOfAssets1",
        "GainLossOnDispositionOfAssets",
        "GainLossOnSaleOfPropertyPlantEquipment",
    ),
}

#: Balances at a moment in time.
BALANCES: Final[dict[str, tuple[str, ...]]] = {
    "cash": (
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ),
    "short_term_investments": (
        "ShortTermInvestments",
        "MarketableSecuritiesCurrent",
        "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
    ),
    "debt_current": (
        "DebtCurrent",
        "LongTermDebtAndCapitalLeaseObligationsCurrent",
        "LongTermDebtCurrent",
        "ShortTermBorrowings",
    ),
    "debt_noncurrent": (
        "LongTermDebtAndCapitalLeaseObligations",
        "LongTermDebtNoncurrent",
    ),
    "debt_total": ("DebtLongtermAndShorttermCombinedAmount", "LongTermDebt"),
    "equity": (
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ),
    "liabilities": ("Liabilities",),
    "assets": ("Assets",),
}

#: Share counts. The first is a balance on the cover page, the second an average over a period.
SHARES_OUTSTANDING: Final = ("EntityCommonStockSharesOutstanding", "CommonStockSharesOutstanding")
DILUTED_SHARES: Final = (
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
)

WANTED_TAGS: Final[frozenset[str]] = frozenset(
    tag for tags in (*FLOWS.values(), *BALANCES.values()) for tag in tags
) | frozenset((*SHARES_OUTSTANDING, *DILUTED_SHARES))
