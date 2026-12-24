from __future__ import annotations

import itertools
import re
from datetime import date
from typing import Any

import pytest

from assay.alerts.polish import MAX_LETTERS, MAX_WORDS
from assay.alerts.words import bullets, headline, risk
from assay.config import LAYER_NAMES, LayerName, load
from assay.record import AcidResult, Evidence, Layer, Specimen

CFG = load()


def specimen(strong: tuple[LayerName, ...] = LAYER_NAMES, **changes: Any) -> Specimen:
    """A made-up finalist whose ``strong`` layers have perfect evidence."""
    layers = []
    for name in LAYER_NAMES:
        rules = CFG.layers[name].evidence
        layers.append(
            Layer(
                layer=name,
                score=90 if name in strong else 40,
                weight=CFG.composite.weights[name],
                strong=name in strong,
                coverage=1,
                veins=0,
                evidence=tuple(
                    Evidence(name=k, value=r.ramp[1], earned=r.points, possible=r.points)
                    for k, r in rules.items()
                ),
            )
        )
    values: dict[str, Any] = {
        "id": "DEMO-2026-12-28",
        "session": date(2026, 12, 28),
        "ticker": "DEMO",
        "name": "Demo Test Data Inc",
        "cik": 1,
        "sector": "Technology",
        "grade": 80.0,
        "struck": True,
        "reasons": (),
        "layers": tuple(layers),
        "acid": (),
        "fall_from_high": 0.41,
        "business_decline": 0.0,
        "insiders_bought": 2_140_000,
        "accounts_to": date(2026, 9, 30),
        "sources": (),
        "config": "demo",
    }
    return Specimen(**{**values, **changes})


COMBINATIONS = [c for n in (3, 4, 5) for c in itertools.combinations(LAYER_NAMES, n)]


@pytest.mark.parametrize("strong", COMBINATIONS)
def test_every_possible_strike_reads_well(strong: tuple[LayerName, ...]) -> None:
    s = specimen(strong)
    reason = headline(s)
    assert 0 < len(reason.split()) < 8
    lines = bullets(s)
    assert 4 <= len(lines) <= 5
    for line in lines:
        assert re.search(r"\d", line), line
        assert len(line.split()) <= MAX_WORDS, line
        assert len(line) <= MAX_LETTERS, line
        assert not re.search(r"[\[\]]", line), line
        assert line.endswith(".")
        assert "None" not in line
    assert lines[-1].startswith("Biggest risk: ")
    assert sum(line.startswith("Biggest risk") for line in lines) == 1


def result(test: str, finding: str, strain: float) -> AcidResult:
    return AcidResult(test=test, verdict="pass", finding=finding, layer="quality", strain=strain)


def test_the_biggest_risk_is_the_narrowest_escape() -> None:
    s = specimen(
        acid=(
            result("dilution", "Share count grew 2.5% in a year", 0.5),
            result("interest_cover", "Operating profit covers interest 3 times", 0.8),
        )
    )
    assert risk(s) == ("Biggest risk: operating profit covers interest 3 times, a thin cushion.")


def test_a_comfortable_margin_is_not_called_a_risk() -> None:
    s = specimen(
        ("quality", "value", "conviction", "dislocation"),
        acid=(result("interest_cover", "Operating profit covers interest 20 times", 0.1),),
    )
    assert risk(s) == "Biggest risk: momentum scored only 40 of 100, so growth may be fading."


def test_a_lack_of_insider_buying_is_never_the_biggest_risk() -> None:
    assert "conviction" not in risk(specimen(("quality", "value", "dislocation", "momentum")))


def test_a_shrinking_business_is_admitted() -> None:
    lines = bullets(specimen(business_decline=0.04))
    assert any("while the business shrank 4% at worst" in line for line in lines)
