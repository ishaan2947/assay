"""What ASSAY writes down: the permanent, public record of each run and each specimen.

Everything in these files may be published. Prices from licensed data never get this far: only
rounded measurements do, and those are exactly the figures the scores were worked out from.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from assay.acid import Reaction, Verdict
from assay.config import LAYER_NAMES, Config, LayerName
from assay.core_sample.core import CoreSpec, Fracture, Stratum
from assay.scoring.grading import Grade, LayerScore

Trigger = Literal["schedule", "manual"]
RunMode = Literal["shadow", "live"]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Evidence(_Record):
    name: str
    value: float | None
    earned: float
    possible: float


class Layer(_Record):
    layer: LayerName
    score: float
    weight: float
    strong: bool
    coverage: float
    veins: int
    evidence: tuple[Evidence, ...]

    @classmethod
    def of(cls, score: LayerScore, config: Config) -> Layer:
        full_marks = sum(f.is_full for f in score.findings)
        rules = config.specimen
        return cls(
            layer=score.layer,
            score=score.score,
            weight=config.composite.weights[score.layer],
            strong=score.strong,
            coverage=score.coverage,
            veins=min(rules.max_veins, full_marks) if score.score >= rules.exceptional else 0,
            evidence=tuple(
                Evidence(name=f.name, value=f.value, earned=f.earned, possible=f.possible)
                for f in score.findings
            ),
        )


class AcidResult(_Record):
    test: str
    verdict: Verdict
    finding: str
    layer: LayerName
    url: str | None = None
    strain: float = 0.0

    @classmethod
    def of(cls, reaction: Reaction) -> AcidResult:
        return cls(
            test=reaction.test,
            verdict=reaction.verdict,
            finding=reaction.finding,
            layer=reaction.layer,
            url=reaction.url,
            strain=round(reaction.strain, 2),
        )


class Source(_Record):
    """A filing the evidence came from."""

    label: str
    filed: date
    url: str


class Specimen(_Record):
    """One finalist: its evidence, its acid tests, and why it was struck or rejected."""

    id: str
    session: date
    ticker: str
    name: str
    cik: int
    sector: str
    grade: float
    struck: bool
    reasons: tuple[str, ...]  # Why it is not a strike. Empty when it is one.
    layers: tuple[Layer, ...]
    acid: tuple[AcidResult, ...]
    fall_from_high: float | None
    business_decline: float
    insiders_bought: float  # Dollars, from the filings themselves.
    accounts_to: date
    sources: tuple[Source, ...]
    config: str

    def __getitem__(self, name: LayerName) -> Layer:
        return next(layer for layer in self.layers if layer.layer == name)

    @property
    def vetoes(self) -> tuple[AcidResult, ...]:
        return tuple(r for r in self.acid if r.verdict == "veto")

    @property
    def strong_layers(self) -> tuple[LayerName, ...]:
        return tuple(layer.layer for layer in self.layers if layer.strong)

    def measured(self, layer: LayerName, name: str) -> float | None:
        return next(e.value for e in self[layer].evidence if e.name == name)

    def core(self) -> CoreSpec:
        """The drawing's inputs, taken only from this record, so it can always be redrawn."""
        evidence = [[layer.layer, e.name, e.value] for layer in self.layers for e in layer.evidence]
        return CoreSpec(
            strata=tuple(Stratum(x.layer, x.score, x.weight, x.veins) for x in self.layers),
            fractures=tuple(Fracture(r.finding, r.layer) for r in self.vetoes),
            evidence=json.dumps(evidence, separators=(",", ":")),
        )


class Finalist(_Record):
    """A finalist's line in the daily log, pointing at the specimen that explains it."""

    ticker: str
    name: str
    grade: float
    struck: bool
    specimen: str


class Attempt(_Record):
    at: datetime
    trigger: Trigger
    healthy: bool
    problems: tuple[str, ...] = ()


class Run(_Record):
    """One trading session's work, including every attempt that failed."""

    session: date
    attempts: tuple[Attempt, ...]
    mode: RunMode
    config: str
    counts: dict[str, int] = {}
    turned_away: dict[str, int] = {}
    coverage: dict[str, float] = {}
    grades: tuple[int, ...] = ()  # How many stocks earned each five-point band, lowest first.
    finalists: tuple[Finalist, ...] = ()

    @property
    def healthy(self) -> bool:
        return any(a.healthy for a in self.attempts)

    @property
    def healthy_on_schedule(self) -> bool:
        return any(a.healthy and a.trigger == "schedule" for a in self.attempts)

    @property
    def finished_at(self) -> datetime | None:
        return next((a.at for a in reversed(self.attempts) if a.healthy), None)


def layers_of(grade: Grade, config: Config) -> tuple[Layer, ...]:
    return tuple(Layer.of(grade[name], config) for name in LAYER_NAMES)
