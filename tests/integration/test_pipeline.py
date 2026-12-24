"""The whole pipeline against an invented market served in the SEC's and Alpaca's own formats."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest

from assay import pipeline
from assay.config import Config
from assay.demo import STORY_ENDS, DemoMarket
from assay.record import Specimen
from assay.scoring.grading import ramp
from tests.integration.conftest import Runner


def by_ticker(findings: pipeline.Findings) -> dict[str, Specimen]:
    return {s.ticker: s for s in findings.specimens}


def test_one_stock_in_the_market_is_worth_speaking_about(assay_day: pipeline.Findings) -> None:
    struck = [s.ticker for s in assay_day.specimens if s.struck]
    assert struck == ["DEMOA"]
    assert assay_day.problems == ()
    assert assay_day.counts == {
        "listed": 69,
        "scanned": 69,
        "drilled": 67,
        "checked_for_insiders": 7,
        "acid_tested": 7,
        "struck": 1,
    }
    assert assay_day.turned_away == {"financial": 1, "penny": 1}


@pytest.mark.parametrize(
    ("ticker", "why"),
    [
        ("DEMOB", "Share count grew 8% in a year"),
        ("DEMOC", "doubts it can stay in business"),
        ("DEMOD", "of its fall came after the last report"),
        ("DEMOE", "not to rely on past accounts"),
        ("DEMOF", "is short of the 75 bar"),
        ("DEMOG", "of debt due within a year"),
    ],
)
def test_each_flaw_is_found_and_named(assay_day: pipeline.Findings, ticker: str, why: str) -> None:
    specimen = by_ticker(assay_day)[ticker]
    assert not specimen.struck
    assert why in specimen.reasons[0]


def test_a_veto_beats_any_grade(assay_day: pipeline.Findings) -> None:
    vetoed = by_ticker(assay_day)["DEMOD"]
    assert vetoed.grade > 85
    assert len(vetoed.strong_layers) >= 3
    assert not vetoed.struck


def test_the_public_record_explains_every_point(
    assay_day: pipeline.Findings, config: Config
) -> None:
    for specimen in assay_day.specimens:
        for layer in specimen.layers:
            rules = config.layers[layer.layer].evidence
            points = sum(
                0.0
                if e.value is None
                else rules[e.name].points * ramp(e.value, *rules[e.name].ramp)
                for e in layer.evidence
            )
            assert layer.score == int(points + 1e-6)
        assert specimen.grade == pytest.approx(
            sum(x.score * x.weight for x in specimen.layers) / 100
        )
        assert specimen.core().recovered == pytest.approx(specimen.grade)


def test_records_survive_being_written_down(assay_day: pipeline.Findings) -> None:
    for specimen in assay_day.specimens:
        again = Specimen.model_validate_json(specimen.model_dump_json())
        assert again == specimen
        assert again.core() == specimen.core()


def test_no_licensed_price_reaches_the_public_record(assay_day: pipeline.Findings) -> None:
    """Closing prices may be used for sums but not published, whole or rounded to cents."""
    market = DemoMarket()
    for specimen in assay_day.specimens:
        text = specimen.model_dump_json()
        price = market.close(specimen.ticker, STORY_ENDS)
        assert f"{price:.2f}" not in text
        assert f"{price:.1f}" not in text


def test_nothing_was_public_before_it_was_filed(run_day: Runner) -> None:
    """Three months earlier the shares were just as cheap, but no insider had bought yet."""
    day = DemoMarket().sessions(120)[0]
    earlier = by_ticker(run_day(day))
    assert "DEMOA" in earlier
    assert earlier["DEMOA"]["conviction"].score == 0


def test_the_skip_over_insider_filings_never_changes_the_outcome(
    run_day: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    quick = run_day()
    monkeypatch.setattr(pipeline, "could_be_finalist", lambda s, c: True)
    full = run_day()
    assert quick.counts["checked_for_insiders"] < quick.counts["drilled"]
    assert full.counts["checked_for_insiders"] == full.counts["drilled"]
    assert full.specimens == quick.specimens


def test_a_day_without_prices_is_a_failure_not_a_quiet_day(run_day: Runner) -> None:
    market = DemoMarket()
    tomorrow = STORY_ENDS.replace(day=29)
    with pytest.raises(pipeline.NotReadyError, match="no SPY close"):
        run_day(tomorrow, market)


def test_a_shrunken_market_is_reported_as_a_problem(
    config: Config, desk_folder: Path, assay_day: pipeline.Findings
) -> None:
    strict = config.health.model_copy(update={"min_universe": 1200})
    problems = pipeline._health(
        assay_day.counts,
        {**assay_day.coverage, "prices": 0.5},
        config.model_copy(update={"health": strict}),
    )
    assert problems == [
        "Only 67 stocks could be drilled, and a survey needs 1,200.",
        "Only 50.0% of prices arrived, and 95% is needed.",
    ]


def test_an_unreadable_insider_filing_lowers_a_grade_and_is_reported(
    run_day: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = DemoMarket.sec

    def flaky(self: DemoMarket, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("0000001001-26-900000.txt"):
            return httpx.Response(503)
        return real(self, request)

    monkeypatch.setattr(DemoMarket, "sec", flaky)
    findings = run_day()
    assert by_ticker(findings)["DEMOA"]["conviction"].score == 0
    assert any("insider filings" in p for p in findings.problems)


def test_logs_never_contain_a_query_string(
    config: Config, desk_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        market = DemoMarket()
        market.prices().closes(["DEMOA"], STORY_ENDS)
        market.desk(desk_folder).company(1001)
    assert "?" not in caplog.text
    assert "symbols=" not in caplog.text
