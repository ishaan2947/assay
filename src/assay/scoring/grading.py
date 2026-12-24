"""Turning measurements into points, points into layers, and layers into one grade.

Every rule here is additive: evidence earns points or it earns nothing. There are no deductions and
no re-weighting, which is what guarantees that losing a piece of data can only ever lower a score.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from assay.config import LAYER_NAMES, Config, Evidence, Layer, LayerName

Measurements = Mapping[str, float | None]


@dataclass(frozen=True, slots=True)
class Finding:
    """One piece of evidence and what it was worth."""

    name: str
    value: float | None
    earned: float
    possible: float

    @property
    def is_missing(self) -> bool:
        return self.value is None

    @property
    def is_full(self) -> bool:
        return self.earned >= self.possible


@dataclass(frozen=True, slots=True)
class LayerScore:
    layer: LayerName
    score: float
    coverage: float
    strong: bool
    findings: tuple[Finding, ...]


@dataclass(frozen=True, slots=True)
class Grade:
    """The five layers and the weighted grade they add up to."""

    layers: tuple[LayerScore, ...]
    total: float

    def __getitem__(self, name: LayerName) -> LayerScore:
        return next(layer for layer in self.layers if layer.layer == name)

    @property
    def strong_layers(self) -> tuple[LayerName, ...]:
        return tuple(layer.layer for layer in self.layers if layer.strong)


def ramp(value: float, zero: float, full: float) -> float:
    """Straight-line credit between ``zero`` and ``full``, clamped to 0..1. Works either way up."""
    return min(1.0, max(0.0, (value - zero) / (full - zero)))


#: Beyond any real measurement, yet small enough to be rounded exactly.
_LIMIT = 1e12


def rounded(value: float, rule: Evidence) -> float:
    """Round to the rule's step, always towards the end of the ramp that earns nothing."""
    zero, full = rule.ramp
    steps = min(_LIMIT, max(-_LIMIT, value)) / rule.step
    whole = math.floor(steps + 1e-9) if full > zero else math.ceil(steps - 1e-9)
    return round(whole * rule.step, 10)


def _usable(value: float | None, rule: Evidence) -> float | None:
    return rounded(value, rule) if value is not None and math.isfinite(value) else None


def score_layer(name: LayerName, rules: Layer, measured: Measurements) -> LayerScore:
    unknown = set(measured) - set(rules.evidence)
    if unknown:
        raise KeyError(f"{name} has no rule for {', '.join(sorted(unknown))}")
    findings = []
    for key, rule in rules.evidence.items():
        value = _usable(measured.get(key), rule)
        credit = 0.0 if value is None else ramp(value, *rule.ramp)
        findings.append(Finding(key, value, round(rule.points * credit, 4), rule.points))
    # Rounded down before it is judged, so the number people see is the number that was tested.
    score = float(math.floor(sum(f.earned for f in findings) + 1e-6))
    coverage = round(sum(f.possible for f in findings if not f.is_missing) / 100, 4)
    return LayerScore(name, score, coverage, score >= rules.strong, tuple(findings))


def grade(config: Config, measured: Mapping[LayerName, Measurements]) -> Grade:
    """Score all five layers. A layer with no measurements at all scores zero."""
    layers = tuple(
        score_layer(name, config.layers[name], measured.get(name, {})) for name in LAYER_NAMES
    )
    weights = config.composite.weights
    total = sum(layer.score * weights[layer.layer] for layer in layers) / 100
    return Grade(layers, round(total, 2))
