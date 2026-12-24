from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from assay.config import LAYER_NAMES, load
from assay.scoring.grading import grade, ramp, rounded, score_layer

CFG = load()
number = st.one_of(
    st.none(),
    st.floats(-1e6, 1e6),
    st.sampled_from([float("nan"), float("inf"), float("-inf"), 1e308, -1e308, 5e-324]),
)


@st.composite
def measurements(draw: st.DrawFn) -> dict[Any, dict[str, float | None]]:
    """Any mixture of values, absurd values and gaps, biased towards the interesting range."""
    out: dict[Any, dict[str, float | None]] = {}
    for name in LAYER_NAMES:
        layer = {}
        for key, rule in CFG.layers[name].evidence.items():
            lo, hi = sorted(rule.ramp)
            near = st.floats(lo - (hi - lo), hi + (hi - lo))
            layer[key] = draw(st.one_of(near, number))
        out[name] = layer
    return out


@given(measurements(), st.data())
def test_losing_any_data_never_raises_any_score(m: dict[Any, Any], data: st.DataObject) -> None:
    before = grade(CFG, m)
    everything = [(name, key) for name in m for key in m[name]]
    lost = data.draw(st.sets(st.sampled_from(everything), min_size=1))
    after = grade(
        CFG, {n: {k: v for k, v in layer.items() if (n, k) not in lost} for n, layer in m.items()}
    )
    assert after.total <= before.total
    assert set(after.strong_layers) <= set(before.strong_layers)
    for name in LAYER_NAMES:
        assert after[name].score <= before[name].score
        assert after[name].coverage <= before[name].coverage


@given(measurements())
def test_scores_stay_in_range_and_repeat_exactly(m: dict[Any, Any]) -> None:
    first = grade(CFG, m)
    assert first == grade(CFG, m)
    assert 0 <= first.total <= 100
    assert all(0 <= layer.score <= 100 and 0 <= layer.coverage <= 1 for layer in first.layers)


@given(measurements(), st.data())
def test_better_evidence_never_lowers_a_score(m: dict[Any, Any], data: st.DataObject) -> None:
    name = data.draw(st.sampled_from(LAYER_NAMES))
    key = data.draw(st.sampled_from(sorted(CFG.layers[name].evidence)))
    zero, full = CFG.layers[name].evidence[key].ramp
    step = data.draw(st.floats(0, 5))
    m[name][key] = data.draw(st.floats(min(zero, full), max(zero, full)))
    before = grade(CFG, m)
    m[name][key] += step * (full - zero)
    assert grade(CFG, m).total >= before.total


def test_a_ramp_works_in_both_directions() -> None:
    assert [ramp(x, 0.0, 10.0) for x in (-5, 0, 5, 10, 99)] == [0, 0, 0.5, 1, 1]
    assert [ramp(x, 3.0, 0.5) for x in (4, 3, 1.75, 0.5, -9)] == [0, 0, 0.5, 1, 1]


def test_perfect_and_absent_evidence() -> None:
    perfect: dict[Any, dict[str, float | None]] = {
        n: {k: rule.ramp[1] for k, rule in CFG.layers[n].evidence.items()} for n in LAYER_NAMES
    }
    assert grade(CFG, perfect).total == 100
    assert len(grade(CFG, perfect).strong_layers) == 5
    nothing = grade(CFG, {})
    assert nothing.total == 0
    assert nothing.strong_layers == ()


def test_unknown_evidence_is_a_bug_not_a_bonus() -> None:
    with pytest.raises(KeyError, match="vibes"):
        score_layer("quality", CFG.layers["quality"], {"vibes": 100.0})


@given(st.sampled_from(LAYER_NAMES), st.data())
def test_rounding_never_flatters(name: Any, data: st.DataObject) -> None:
    key = data.draw(st.sampled_from(sorted(CFG.layers[name].evidence)))
    rule = CFG.layers[name].evidence[key]
    value = data.draw(st.floats(min(rule.ramp) * 2 - 1, max(rule.ramp) * 2 + 1))
    kept = rounded(value, rule)
    assert abs(kept - value) <= rule.step * 1.001
    assert ramp(kept, *rule.ramp) <= ramp(value, *rule.ramp) + 1e-9


def test_every_score_can_be_recomputed_from_what_is_published() -> None:
    measured: dict[Any, Any] = {
        name: {k: sum(r.ramp) / 2 + r.step * 0.37 for k, r in CFG.layers[name].evidence.items()}
        for name in LAYER_NAMES
    }
    first = grade(CFG, measured)
    published = {layer.layer: {f.name: f.value for f in layer.findings} for layer in first.layers}
    assert grade(CFG, published) == first
    assert all(layer.score == int(layer.score) for layer in first.layers)
