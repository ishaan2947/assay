from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from assay import pipeline
from assay.config import Config, load
from assay.demo import STORY_ENDS, DemoMarket

Runner = Callable[..., pipeline.Findings]


def demo_config() -> Config:
    """The real thresholds. Only the size of the universe differs, because the demo is small."""
    cfg = load()
    health = cfg.health.model_copy(update={"min_universe": 20})
    return cfg.model_copy(update={"health": health})


@pytest.fixture(scope="session")
def config() -> Config:
    return demo_config()


@pytest.fixture(scope="session")
def desk_folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("desk")


@pytest.fixture(scope="session")
def assay_day(config: Config, desk_folder: Path) -> pipeline.Findings:
    market = DemoMarket()
    desk = market.desk(desk_folder)
    return pipeline.run(STORY_ENDS, config, market.edgar(), desk, market.prices())


@pytest.fixture
def run_day(config: Config, tmp_path: Path) -> Runner:
    def run(day: date = STORY_ENDS, market: DemoMarket | None = None) -> pipeline.Findings:
        market = market or DemoMarket(day, ordinary=20)
        return pipeline.run(day, config, market.edgar(), market.desk(tmp_path), market.prices())

    return run
