"""Made-up backtest results, for testing how results are told. None of these numbers is real."""

from __future__ import annotations

from datetime import date

from assay.research.summary import Find, Group, Period, Results, Stat

BETTER = Stat(days=30, count=48, edge=0.036, low=0.01, high=0.06)
WORSE = Stat(days=90, count=47, edge=-0.036, low=-0.06, high=-0.01)
EVEN = Stat(days=180, count=46, edge=0.036, low=-0.01, high=0.08)
FEW = Stat(days=365, count=4)
LOSER = Find(
    day=date(2020, 2, 21),
    ticker="LOSS",
    cik=1,
    name="Invented Loser Inc",
    grade=77.25,
    layers={},
    alerted=True,
    bought=date(2020, 2, 24),
    results={30: (-0.41, -0.12), 90: (-0.52, 0.03)},
    stopped=(90,),
)


def made_up(period: Period, config: str) -> Results:
    names = (
        "Every stock drilled",
        "Finalists",
        "Rejected by the acid",
        "Survived the acid",
        "Strikes",
    )
    bands = ("0 to 20", "20 to 30", "30 to 40", "40 to 50", "50 to 60", "60 and up")
    return Results(
        period=period,
        config=config,
        first=date(2019, 1, 4),
        last=date(2026, 12, 18),
        prices_to=date(2026, 11, 30),
        weeks=416,
        cost_bps_per_side=20,
        companies=3000,
        drilled_a_week=1234.5,
        linked=0.987,
        turned_away={"penny": 99.5},
        finalists=1500,
        rejected={"vetoed": 1200, "short of the bar": 290, "struck": 10},
        groups=tuple(Group(name=name, stats=(BETTER, WORSE, EVEN, FEW)) for name in names),
        bands=tuple(Group(name=name, stats=(BETTER, WORSE, EVEN, FEW)) for name in bands),
        strikes=(LOSER,),
        known={"value.fcf_yield": 0.8},
        benchmark={2022: -0.195, 2023: 0.24},
    )
