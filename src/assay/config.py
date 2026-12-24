"""Typed view of ``config/assay.toml``, the only place thresholds are allowed to live."""

from __future__ import annotations

import hashlib
import tomllib
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

LayerName = Literal["quality", "value", "dislocation", "conviction", "momentum"]

#: Surface to bedrock, the order the strata are drawn in.
LAYER_NAMES: tuple[LayerName, ...] = (
    "momentum",
    "conviction",
    "dislocation",
    "value",
    "quality",
)

Percent = Annotated[float, Field(ge=0, le=100)]
Fraction = Annotated[float, Field(ge=0, le=1)]
PositiveInt = Annotated[int, Field(gt=0)]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Evidence(_Section):
    points: Annotated[float, Field(gt=0)]
    ramp: tuple[float, float]
    step: Annotated[float, Field(gt=0)]

    @model_validator(mode="after")
    def _ramp_can_be_climbed(self) -> Self:
        if self.ramp[0] == self.ramp[1]:
            raise ValueError("a ramp needs two different ends")
        if any(abs(end / self.step - round(end / self.step)) > 1e-6 for end in self.ramp):
            raise ValueError("both ends of a ramp must be whole numbers of steps")
        return self


class Layer(_Section):
    strong: Percent
    evidence: dict[str, Evidence]
    window_days: PositiveInt | None = None

    @model_validator(mode="after")
    def _points_total_100(self) -> Self:
        total = sum(e.points for e in self.evidence.values())
        if abs(total - 100) > 1e-9:
            raise ValueError(f"evidence points must add up to 100, not {total:g}")
        return self


class Survey(_Section):
    min_price_usd: float
    min_median_dollar_volume: float
    liquidity_window: PositiveInt
    min_market_cap_usd: float
    min_price_history_sessions: PositiveInt
    excluded_sic_ranges: list[tuple[int, int]]

    def excludes_sic(self, sic: int | None) -> bool:
        return sic is not None and any(lo <= sic <= hi for lo, hi in self.excluded_sic_ranges)


class Composite(_Section):
    weights: dict[LayerName, float]

    @model_validator(mode="after")
    def _weights_cover_every_layer(self) -> Self:
        if set(self.weights) != set(LAYER_NAMES):
            raise ValueError("every layer needs exactly one weight")
        if abs(sum(self.weights.values()) - 100) > 1e-9:
            raise ValueError("composite weights must add up to 100")
        return self


class Specimen(_Section):
    exceptional: Percent
    max_veins: PositiveInt


class Finalists(_Section):
    min_grade: Percent
    min_strong_layers: PositiveInt
    max_per_day: PositiveInt


class Acid(_Section):
    max_share_growth: float
    recent_offering_days: PositiveInt
    restatement_lookback_days: PositiveInt
    late_filing_lookback_days: PositiveInt
    distress_lookback_days: PositiveInt
    min_interest_cover: float
    unreported_interest_rate: Fraction
    max_debt_due_to_liquidity: float
    trap_revenue_fall: Fraction
    trap_years_shrinking: PositiveInt
    max_one_off_share: float
    min_cash_backing: float
    earnings_blackout_days: PositiveInt
    deal_lookback_days: PositiveInt
    shock_fall: Fraction
    shock_window_sessions: PositiveInt
    min_fall_before_report: Fraction


class Strike(_Section):
    min_grade: Percent
    min_strong_layers: Annotated[int, Field(ge=3)]
    min_evidence_coverage: Fraction
    max_fundamentals_age_days: PositiveInt


class Alerts(_Section):
    # The upper limits here are the promise made in the README, so the type system holds them too.
    max_per_day: Annotated[int, Field(ge=0, le=1)]
    max_per_30_days: Annotated[int, Field(ge=0, le=2)]
    ticker_cooldown_days: Annotated[int, Field(ge=90)]


class Shadow(_Section):
    days: Annotated[int, Field(ge=14)]
    min_healthy_share: Fraction
    max_consecutive_misses: Annotated[int, Field(ge=0)]


class Health(_Section):
    min_universe: PositiveInt
    min_price_coverage: Fraction
    min_fundamentals_coverage: Fraction
    min_insider_coverage: Fraction


class Ledger(_Section):
    grade_after_days: list[PositiveInt]
    benchmark: str
    min_results_to_average: Annotated[int, Field(ge=10)]


class Backtest(_Section):
    cost_bps_per_side: Annotated[float, Field(ge=0)]
    development_end: date
    holding_days: list[PositiveInt]
    headline_days: PositiveInt

    @model_validator(mode="after")
    def _headline_is_measured(self) -> Self:
        if self.headline_days not in self.holding_days:
            raise ValueError("headline_days must be one of holding_days")
        return self


class Config(_Section):
    survey: Survey
    layers: dict[LayerName, Layer]
    composite: Composite
    specimen: Specimen
    finalists: Finalists
    acid: Acid
    strike: Strike
    alerts: Alerts
    shadow: Shadow
    health: Health
    ledger: Ledger
    backtest: Backtest

    @model_validator(mode="after")
    def _all_layers_present(self) -> Self:
        if set(self.layers) != set(LAYER_NAMES):
            raise ValueError(f"expected exactly these layers: {', '.join(LAYER_NAMES)}")
        return self

    def fingerprint(self) -> str:
        """Short hash of every threshold, stamped on each run so a changed bar is visible."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:12]


DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "assay.toml"


@lru_cache(maxsize=8)
def load(path: Path = DEFAULT_PATH) -> Config:
    with path.open("rb") as handle:
        return Config.model_validate(tomllib.load(handle))
