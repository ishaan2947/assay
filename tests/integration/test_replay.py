"""The replay reads other files than the live run, and must come to the same conclusions."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl
import pytest

from assay import cli, config, pipeline
from assay.demo import DemoMarket
from assay.pipeline import Findings
from assay.research.replay import Crew
from assay.research.study import Material, Study
from assay.research.summary import Period, Results
from tests.fixtures.archives import DemoArchives, rename

CHRISTMAS_EVE = date(2026, 12, 24)  # The last session of its week, so the replay surveys it too.
CUT = date(2026, 9, 30)
TAPE_ENDS = date(2027, 1, 29)

_BASE = config.load()
RULES = _BASE.model_copy(
    update={
        # The invented market is small and recent. Every threshold that judges a stock is real.
        "health": _BASE.health.model_copy(update={"min_universe": 20}),
        "backtest": _BASE.backtest.model_copy(update={"development_end": CUT}),
    }
)


def study(archives: DemoArchives, folder: Path) -> Study:
    return Study(
        archives.edgar(),
        folder,
        RULES,
        tape_begins=date(2021, 1, 1),
        volumes_begin=date(2025, 1, 1),
        study_begins=date(2026, 7, 1),
        today=TAPE_ENDS,
    )


def archives() -> DemoArchives:
    """The invented market, given the kinds of trouble that real archives are full of."""
    made = DemoArchives(date(2021, 1, 1), TAPE_ENDS)
    seen = made.listings
    seen["DEMOA"] = rename(seen["DEMOA"], date(2025, 3, 3), "DEMOZ", "RENAMED01")
    seen["DEMOF"].split_on = date(2026, 2, 17)
    seen["DXAA"].gone_after = date(2026, 10, 14)
    # One day in five has no price, as happens when nobody failed to deliver.
    made.silent = lambda ticker, day: (day.toordinal() + len(ticker)) % 5 == 2
    return made


@pytest.fixture(scope="module")
def replayed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Results, pl.DataFrame]:
    return study(archives(), tmp_path_factory.mktemp("study")).run("held-out")


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory) -> Findings:
    market = DemoMarket(today=CHRISTMAS_EVE, ordinary=30)
    desk = market.desk(tmp_path_factory.mktemp("desk"))
    return pipeline.run(CHRISTMAS_EVE, RULES, market.edgar(), desk, market.prices())


def test_a_replayed_day_ends_just_as_it_did_live(
    replayed: tuple[Results, pl.DataFrame], live: Findings
) -> None:
    results, found = replayed
    that_day = {row["ticker"]: row for row in found.filter(day=CHRISTMAS_EVE).to_dicts()}
    assert len(live.specimens) == 7
    assert set(that_day) == {s.ticker.replace("DEMOA", "DEMOZ") for s in live.specimens}
    for specimen in live.specimens:
        then = that_day[specimen.ticker.replace("DEMOA", "DEMOZ")]
        assert then["struck"] == specimen.struck
        assert then["reasons"].split("; ")[0] == "".join(specimen.reasons[:1])
        for layer in specimen.layers:
            # Prices from before a split were printed in other units, so they round differently.
            assert then[layer.layer] == pytest.approx(layer.score, abs=1), specimen.ticker
    assert sum(s.struck for s in live.specimens) == 1
    assert results.linked == 1


def test_every_find_is_listed_with_what_became_of_it(
    replayed: tuple[Results, pl.DataFrame],
) -> None:
    results, found = replayed
    assert {find.ticker for find in results.strikes} == {"DEMOZ"}
    first = results.strikes[0]
    assert first.alerted
    assert first.bought is not None
    assert first.bought > first.day
    assert set(first.results) >= {30}
    assert 365 not in first.results  # Nobody knows yet.
    assert results.finalists == found.height == sum(results.rejected.values())
    assert results.first > CUT
    assert results.benchmark[2025] == pytest.approx(0.09, abs=0.06)
    assert results.known["quality.roic"] == 1


def drill(material: Material) -> pl.DataFrame:
    with Crew(material.archive) as crew:
        return crew.drill(material.jobs)[0]


def gather(period: Period, made: DemoArchives, folder: Path) -> Material:
    return study(made, folder).gather(period)


def test_a_company_that_vanished_is_still_surveyed_and_sold_at_its_last_price(
    tmp_path: Path,
) -> None:
    made = archives()
    gone = made.listings["DXAA"]
    made.silent = lambda ticker, day: ticker != "DXAA" and day.toordinal() % 5 == 2
    rows = drill(gather("held-out", made, tmp_path)).filter(cik=gone.company.cik)
    assert rows["day"].to_list() == [date(2026, 10, 2), date(2026, 10, 9)]
    last = rows.row(1, named=True)
    assert last["bought"] == date(2026, 10, 12)
    assert last["stopped_30"]
    final = gone.printed(date(2026, 10, 14)) / gone.printed(last["bought"]) - 1
    assert last["own_30"] == pytest.approx(final, abs=0.001)


def test_the_development_run_is_never_shown_the_held_out_years(tmp_path: Path) -> None:
    made = archives()
    results, _ = study(made, tmp_path).run("development")
    assert results.prices_to <= CUT
    assert results.last <= CUT
    dated = [url for url in made.asked if "cnsfails" in url or "_q" in url or "form345" in url]
    assert len(dated) > 100
    assert not [
        url for url in dated if "2027" in url or "cnsfails202610" in url or "2026_q4" in url
    ]
    strikes = [find for find in results.strikes if 90 in find.results]
    assert not strikes  # Ninety days on would have been past the cut.


def test_the_command_keeps_its_results_and_will_not_score_the_same_years_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    made, out = archives(), tmp_path / "research"
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "someone@example.com")
    monkeypatch.setattr(cli, "Study", lambda _, folder, __: study(made, folder))
    monkeypatch.setattr(config, "load", lambda: RULES)

    def backtest(period: str) -> int:
        folders = ["--out", str(out), "--folder", str(tmp_path / "files")]
        return cli.main(["backtest", period, *folders])

    assert backtest("held-out") == 1
    assert "development years first" in capsys.readouterr().err
    assert backtest("development") == 0
    assert backtest("held-out") == 0
    told = capsys.readouterr().out
    assert "## The held-out period" in told
    assert "| Survived the acid |" in told
    kept = Results.load(out / "held-out.json")
    assert kept.config == RULES.fingerprint()
    finds = pl.read_csv(out / "held-out-finalists.csv", try_parse_dates=True)
    assert finds.height == kept.finalists
    assert {"day", "ticker", "grade", "quality", "reasons", "own_30", "market_30"} < set(
        finds.columns
    )
    before = (out / "held-out.json").read_bytes()
    assert backtest("held-out") == 1
    assert "scored once" in capsys.readouterr().err
    assert (out / "held-out.json").read_bytes() == before
