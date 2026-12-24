from __future__ import annotations

import tomllib
from typing import Any

import pytest
from pydantic import ValidationError

from assay import config


@pytest.fixture
def raw() -> dict[str, Any]:
    return tomllib.loads(config.DEFAULT_PATH.read_text(encoding="utf-8"))


def test_the_committed_config_is_valid() -> None:
    cfg = config.load()
    assert set(cfg.layers) == set(config.LAYER_NAMES)
    assert cfg.strike.min_strong_layers >= 3


def test_the_anti_spam_promises_cannot_be_configured_away(raw: dict[str, Any]) -> None:
    for key, value in (("max_per_day", 2), ("max_per_30_days", 3), ("ticker_cooldown_days", 89)):
        loosened = {**raw, "alerts": {**raw["alerts"], key: value}}
        with pytest.raises(ValidationError):
            config.Config.model_validate(loosened)


def test_a_strike_always_needs_three_strong_layers(raw: dict[str, Any]) -> None:
    raw["strike"]["min_strong_layers"] = 2
    with pytest.raises(ValidationError):
        config.Config.model_validate(raw)


def test_points_that_do_not_total_100_are_refused(raw: dict[str, Any]) -> None:
    raw["layers"]["quality"]["evidence"]["roic"]["points"] = 26
    with pytest.raises(ValidationError, match="add up to 100"):
        config.Config.model_validate(raw)


def test_the_distance_judged_by_has_to_be_one_that_is_measured(raw: dict[str, Any]) -> None:
    raw["backtest"]["headline_days"] = 45
    with pytest.raises(ValidationError, match="one of holding_days"):
        config.Config.model_validate(raw)


def test_a_typo_is_an_error_not_a_silent_default(raw: dict[str, Any]) -> None:
    raw["strike"]["min_graed"] = 10
    with pytest.raises(ValidationError):
        config.Config.model_validate(raw)


def test_fingerprint_changes_when_any_threshold_changes(raw: dict[str, Any]) -> None:
    before = config.Config.model_validate(raw).fingerprint()
    raw["acid"]["min_interest_cover"] = 2.1
    assert config.Config.model_validate(raw).fingerprint() != before
