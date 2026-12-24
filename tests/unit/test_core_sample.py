from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from assay.config import LAYER_NAMES, LayerName, load
from assay.core_sample.core import CoreSpec, Fracture, Stratum, draw
from assay.core_sample.plate import describe, plate, to_png
from assay.core_sample.prng import Stream

WEIGHTS = load().composite.weights


def spec(
    scores: dict[LayerName, float],
    veins: dict[LayerName, int] | None = None,
    fractures: tuple[Fracture, ...] = (),
    evidence: str = "demo",
) -> CoreSpec:
    strata = tuple(
        Stratum(name, scores[name], WEIGHTS[name], (veins or {}).get(name, 0))
        for name in LAYER_NAMES
    )
    return CoreSpec(strata, fractures, evidence)


GOOD: dict[LayerName, float] = {
    "momentum": 71,
    "conviction": 92,
    "dislocation": 88,
    "value": 81,
    "quality": 86,
}
CRACK = Fracture("Debt due within a year exceeds cash", "quality")


def render(s: CoreSpec) -> str:
    return plate(s, title="Demo sample", strong_at=lambda _: 70, bar=75)


def test_the_same_data_always_draws_the_same_core() -> None:
    first = render(spec(GOOD, {"value": 2}, (CRACK,)))
    second = render(spec(GOOD, {"value": 2}, (CRACK,)))
    assert first == second


def test_the_drawing_is_identical_on_every_machine() -> None:
    """If this fails without a deliberate change to the art, old core samples would be redrawn."""
    digest = hashlib.sha256(render(spec(GOOD, {"value": 2}, (CRACK,))).encode()).hexdigest()
    assert digest[:16] == "2498fd0cd8ab34a6"


def test_different_evidence_draws_a_different_core() -> None:
    assert render(spec(GOOD, evidence="a")) != render(spec(GOOD, evidence="b"))


@settings(max_examples=25, deadline=None)
@given(st.fixed_dictionaries({name: st.integers(0, 100) for name in LAYER_NAMES}))
def test_thickness_is_exactly_the_points_earned(scores: dict[LayerName, float]) -> None:
    s = spec(scores)
    drawing = draw(s, cm=5.0)
    for name in LAYER_NAMES:
        top, bottom = drawing.spans[name]
        assert (bottom - top) / 5.0 == pytest.approx(scores[name] * WEIGHTS[name] / 100)
    assert s.recovered == pytest.approx(sum(scores[n] * WEIGHTS[n] for n in LAYER_NAMES) / 100)
    ET.fromstring(render(s))  # noqa: S314 - our own output, checked for well-formedness


def test_gold_appears_only_with_veins() -> None:
    gold = "#dba11f"
    assert gold not in draw(spec(GOOD)).svg
    assert draw(spec(GOOD, {"value": 3})).svg.count(gold) == 3


def test_every_veto_breaks_the_core_and_says_why() -> None:
    whole = draw(spec(GOOD))
    broken = draw(spec(GOOD, fractures=(CRACK, Fracture("Share count up 9%", "momentum"))))
    assert whole.fracture_depths == ()
    assert "<use" not in whole.svg
    assert len(broken.fracture_depths) == 2
    assert broken.svg.count("<use") == 3
    # Each break sits inside the layer it discredits.
    top, bottom = broken.spans["quality"]
    assert top < broken.fracture_depths[0] < bottom
    text = describe(spec(GOOD, fractures=(CRACK,)), "X")
    assert "Debt due within a year exceeds cash" in text


def test_an_empty_run_still_draws() -> None:
    nothing: dict[LayerName, float] = dict.fromkeys(LAYER_NAMES, 0.0)
    ET.fromstring(render(spec(nothing, fractures=(CRACK,))))  # noqa: S314


def test_ids_do_not_collide_when_two_cores_share_a_page() -> None:
    ids = [set(re.findall(r'id="([^"]+)"', render(spec(GOOD, evidence=e)))) for e in "ab"]
    assert not ids[0] & ids[1]


def test_labels_are_escaped() -> None:
    svg = render(spec(GOOD, fractures=(Fracture("<script>&", "value"),)))
    assert "<script>" not in svg


def test_png_renders_without_system_fonts() -> None:
    png = to_png(render(spec(GOOD)), 640)
    assert png.startswith(b"\x89PNG")
    assert len(png) > 50_000


def test_the_random_stream_is_pinned() -> None:
    stream = Stream("assay")
    assert [round(stream.unit(), 12) for _ in range(3)] == [
        0.898477041235,
        0.052838264049,
        0.300767225372,
    ]
