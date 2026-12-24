"""The parts of the replay that turn messy archives into something that can be trusted."""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

import httpx
import numpy as np
import polars as pl
import pytest

from assay.config import load
from assay.data.edgar import Edgar
from assay.data.http import PoliteClient, ProviderError
from assay.market_calendar import sessions_between
from assay.research import report, summary, tape
from assay.research.library import CLOSES, DEALINGS, VOLUMES, stock
from assay.research.outcomes import Market, outcomes
from assay.research.quotes import Quotes, Share, Splits, find_splits
from assay.research.register import lines, owners, read_dealings, tickers_in, with_owner
from assay.research.replay import survey_days
from assay.research.study import StudyError, check_order
from assay.research.summary import Group, Stat, Terms, first_finds, luck, stat
from tests.fixtures.archives import VOLUME_HEADINGS, zipped
from tests.fixtures.results import BETTER, EVEN, FEW, WORSE, made_up

DAYS = sessions_between(date(2020, 1, 2), date(2021, 6, 30))
SESSIONS = np.array([d.toordinal() for d in DAYS], dtype=np.int32)


# The library


def test_files_are_found_by_what_the_page_says_not_by_guessing() -> None:
    page = """
      <a href="/files/node/add/data_distribution/individual_security_2019_q4.zip">2019 Q4</a>
      <a href="/files/opa/data/individual_security_2012_q10.zip">2012 Q1</a>
      <a href="/files/opa/data/individual_security_exchange_2012_q1.zip">another series</a>"""
    found = VOLUMES.listed(page)
    assert list(found) == [
        (date(2019, 10, 1), date(2019, 12, 31)),
        (date(2012, 1, 1), date(2012, 3, 31)),
    ]
    assert found[date(2012, 1, 1), date(2012, 3, 31)].endswith("/individual_security_2012_q10.zip")
    halves = CLOSES.listed('<a href="/x/cnsfails202402a.zip"><a href="/y/cnsfails202402b_0.zip">')
    assert list(halves) == [
        (date(2024, 2, 1), date(2024, 2, 15)),
        (date(2024, 2, 16), date(2024, 2, 29)),
    ]


def test_a_hole_in_the_archives_stops_the_study(tmp_path: Path) -> None:
    links = [f'<a href="/files/{y}q{q}_form345.zip">' for y in (2020, 2021) for q in (1, 2, 4)]
    client = PoliteClient(
        "SEC", per_second=1e6,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text="".join(links))),
    )  # fmt: skip
    edgar = Edgar("someone@example.com", client)
    with pytest.raises(ProviderError, match="between 2020-06-30 and 2020-10-01"):
        stock(edgar, DEALINGS, date(2020, 2, 1), date(2021, 2, 1), tmp_path)
    with pytest.raises(ProviderError, match="listed from 2019-01-01"):
        stock(edgar, DEALINGS, date(2019, 1, 1), date(2020, 2, 1), tmp_path)
    assert len(stock(edgar, DEALINGS, date(2020, 2, 1), date(2020, 5, 1), tmp_path)) == 2


# The tape


def test_volumes_keep_ordinary_shares_and_count_thousands(tmp_path: Path) -> None:
    rows = [
        VOLUME_HEADINGS,
        "20240102,Stock,BRK.B,10,1,1,9,2000.5,9,9,9,499.5,9,9,9",
        "20240102,ETF,SPY,10,1,1,9,50000,9,9,9,1,9,9,9",
    ]
    path = tmp_path / "q1.zip"
    path.write_bytes(zipped(volumes__csv="\n".join(rows)))
    assert tape.read_volumes(path).rows() == [(date(2024, 1, 2), "BRKB", 2_500_000.0)]

    path.write_bytes(zipped(volumes__csv="Date,Security,Ticker\n20240102,Stock,A"))
    with pytest.raises(ValueError, match="no hiddenvol, litvol among"):
        tape.read_volumes(path)


# The register


@pytest.mark.parametrize(
    ("typed", "tickers"),
    [
        ("AAPL", ["AAPL"]),
        ("NYSE: BRK.A, BRK.B", ["BRKA", "BRKB"]),
        ("BRK/B", ["BRKB"]),
        ("GOOG/GOOGL", ["GOOG", "GOOGL"]),
        ("(NASDAQ GS: ABCD)", ["ABCD"]),
        ("LEN and LEN.B", ["LEN", "LENB"]),
        ("N/A", []),
        ("none", []),
        ("Not Applicable", []),
        ("", []),
    ],
)
def test_tickers_are_read_out_of_whatever_was_typed(typed: str, tickers: list[str]) -> None:
    assert tickers_in(typed) == tickers


def closes(*rows: tuple[str, str, date, date]) -> pl.DataFrame:
    """A quote every session for each (CUSIP, ticker, first day, last day)."""
    table = [
        (day, cusip, ticker, 10.0)
        for cusip, ticker, first, last in rows
        for day in sessions_between(first, last)
    ]
    schema = {"day": pl.Date, "cusip": pl.String, "ticker": pl.String, "close": pl.Float64}
    return pl.DataFrame(table, schema=schema, orient="row").sort("cusip", "day")


def filings(*rows: tuple[int, str, date]) -> pl.DataFrame:
    schema = {"cik": pl.Int64, "ticker": pl.String, "filed": pl.Date}
    return pl.DataFrame(rows, schema=schema, orient="row")


def test_a_ticker_passed_on_belongs_to_whoever_used_it_then() -> None:
    table = closes(
        ("OLDCO", "META", date(2020, 1, 2), date(2021, 3, 1)),
        ("NEWCO", "FB", date(2020, 1, 2), date(2022, 6, 8)),
        ("NEWCO", "META", date(2022, 6, 9), date(2023, 6, 1)),
    )
    names = filings(
        *((11, "META", date(2020, m, 5)) for m in (2, 5, 8, 11)),
        *((22, "FB", date(2020 + y, m, 5)) for y in (0, 1) for m in (2, 5, 8, 11)),
        *((22, "META", date(2022 + y, m, 5)) for y in (0, 1) for m in (2, 8)),
        (99, "FB", date(2021, 5, 6)),  # Somebody typed the wrong ticker once.
    )
    owned = owners(names, table)
    asked = pl.DataFrame(
        {
            "cusip": ["OLDCO", "NEWCO", "NEWCO", "NEWCO"],
            "day": [date(2020, 6, 1), date(2020, 6, 1), date(2021, 5, 20), date(2023, 5, 1)],
        }
    )
    found = with_owner(asked, owned).sort("day", "cusip")
    assert found["cik"].to_list() == [22, 11, 22, 22]


def test_a_share_is_followed_through_new_names_and_new_numbers() -> None:
    table = closes(
        ("A1", "PCLN", date(2019, 1, 2), date(2020, 2, 26)),
        ("A2", "BKNG", date(2020, 2, 27), date(2021, 6, 1)),  # New name, new number, one owner.
        ("B1", "HOLD", date(2019, 1, 2), date(2020, 5, 1)),
        ("B2", "HOLD", date(2020, 5, 4), date(2021, 6, 1)),  # New owner, same ticker.
        ("C1", "HOLD", date(2021, 9, 1), date(2021, 12, 1)),  # Another company, months later.
    )
    names = filings(
        *((1, t, d) for t, d in (("PCLN", date(2019, 5, 1)), ("BKNG", date(2020, 8, 3)))),
        *((2, "HOLD", d) for d in (date(2019, 5, 1), date(2019, 9, 2))),
        *((3, "HOLD", d) for d in (date(2020, 8, 3), date(2020, 12, 2))),
        (4, "HOLD", date(2021, 10, 1)),
    )
    family = lines(table, owners(names, table))
    assert family["A1"] == family["A2"] == ("A1", "A2")
    assert family["B1"] == family["B2"] == ("B1", "B2")
    assert family["C1"] == ("C1",)


def test_insider_trades_follow_the_same_rules_as_the_live_run(tmp_path: Path) -> None:
    head = (
        "ACCESSION_NUMBER\tFILING_DATE\tDOCUMENT_TYPE\tISSUERCIK\tISSUERTRADINGSYMBOL\tAFF10B5ONE"
    )
    path = tmp_path / "2024q1.zip"
    path.write_bytes(
        zipped(
            SUBMISSION__tsv="\n".join(
                [
                    head,
                    "a-1\t05-MAR-2024\t4\t0000000042\tDEMO\t0",
                    "a-2\t06-MAR-2024\t4\t42\tDEMO\ttrue",  # Arranged long before.
                    "a-3\t07-MAR-2024\t5\t42\tDEMO\t0",  # Not a Form 4.
                    "a-4\t08-MAR-2024\t4/A\t42\tDEMO\t",
                ]
            ),
            REPORTINGOWNER__tsv="\n".join(
                [
                    "ACCESSION_NUMBER\tRPTOWNERCIK\tRPTOWNER_TITLE",
                    "a-1\t7\tChief Executive Officer",
                    "a-1\t8\tVice President",
                    *(f"a-{n}\t9\tDirector" for n in (2, 3, 4)),
                ]
            ),
            NONDERIV_TRANS__tsv="\n".join(
                [
                    "ACCESSION_NUMBER\tTRANS_DATE\tTRANS_CODE\tTRANS_SHARES\tTRANS_PRICEPERSHARE\t"
                    "SHRS_OWND_FOLWNG_TRANS",
                    "a-1\t04-MAR-2024\tP\t1000\t12.5\t5000",
                    "a-1\t04-MAR-2024\tA\t1000\t12.5\t5000",
                    "a-1\t04-MAR-2024\tP\t1000\t\t5000",
                    "a-2\t04-MAR-2024\tP\t1000\t12.5\t5000",
                    "a-2\t04-MAR-2024\tS\t1000\t12.5\t5000",
                    "a-3\t04-MAR-2024\tP\t1000\t12.5\t5000",
                    "a-4\t04-MAR-2024\tP\t900\t12.5\t",
                ]
            ),
        )
    )
    names, trades = read_dealings(path)
    assert names.unique(["cik", "ticker"]).select("cik", "ticker").rows() == [(42, "DEMO")]
    kept = trades.select("accession", "bought", "owner", "senior", "shares", "amended").rows()
    assert kept == [
        ("a-1", True, 7, True, 1000.0, False),
        ("a-2", False, 9, False, 1000.0, False),
        ("a-4", True, 9, False, 900.0, True),
    ]


# Quotes


def quotes(*closes: float, start: int = 0) -> Quotes:
    return Quotes(SESSIONS[start : start + len(closes)], np.array(closes, dtype=np.float64))


def on(index: int) -> int:
    return int(SESSIONS[index])


def test_one_wrong_price_between_two_right_ones_is_dropped() -> None:
    seen = quotes(10, 10.2, 102, 10.1, 5, 5.1).without_slips()
    assert seen.close.tolist() == [10, 10.2, 10.1, 5, 5.1]  # A fall that lasts is kept.


def test_a_split_needs_the_share_count_to_agree() -> None:
    fell = quotes(400, 404, 101, 100)
    grew = [(on(0) - 50, 1e6), (on(3) + 30, 4.02e6)]
    assert find_splits(fell, [grew]).factor.tolist() == [4, 4, 1, 1]
    flat = [(on(0) - 50, 1e6), (on(3) + 30, 1.01e6)]
    assert find_splits(fell, [flat]).factor.tolist() == [1, 1, 1, 1]
    # A company with several share classes may leave out one count and give the other.
    assert find_splits(fell, [flat, grew]).factor.tolist() == [4, 4, 1, 1]


def test_an_unexplained_fall_is_a_loss_and_an_unexplained_jump_is_no_gain() -> None:
    before_only = [[(on(0) - 50, 1e6)]]
    fell = find_splits(quotes(100, 100, 50, 50), before_only)
    assert fell.factor.tolist() == [1, 1, 1, 1]
    assert fell.doubts == (2,)
    rose = find_splits(quotes(1, 1, 10, 10), before_only)
    assert rose.factor.tolist() == [0.1, 0.1, 1, 1]
    assert rose.doubts == (2,)
    odd = find_splits(quotes(100, 100, 57, 57), before_only)  # Not the shape of any split.
    assert odd.doubts == ()


def share(seen: Quotes, **more: object) -> Share:
    return Share(seen, find_splits(seen, []), SESSIONS, **more)  # type: ignore[arg-type]


def test_short_gaps_are_bridged_and_long_ones_are_not() -> None:
    days = np.concatenate([SESSIONS[:3], SESSIONS[8:10], SESSIONS[40:42]])
    history = share(Quotes(days, np.arange(1.0, 8.0))).history()
    assert history.close_on(DAYS[5]) == 3
    assert history.close_on(DAYS[9]) == 5
    assert history.close_on(DAYS[39]) is None
    assert len(history) == 8 + 2 + 10 + 2


def test_parting_with_half_the_business_is_not_a_fall() -> None:
    seen = quotes(100, 101, 55, 56)
    kept = share(seen, spun_off=np.array([on(2) + 3], dtype=np.int32)).history()
    assert kept.intact.tolist() == pytest.approx([100 * 55 / 101, 55, 55, 56])
    assert kept.close.tolist() == [100, 101, 55, 56]
    assert share(seen).history().intact.tolist() == [100, 101, 55, 56]


# Outcomes


def market(*closes: float) -> Market:
    return Market(quotes(*closes), SESSIONS)


def test_buying_waits_for_the_next_close_and_both_sides_start_together() -> None:
    rising = [100 + i for i in range(60)]
    flat = [50.0] * 60
    flat[1] = 40.0  # The price on the first day anybody could have bought.
    found = outcomes(share(quotes(*flat)), DAYS[0], market(*rising), (30, 90))
    assert found["bought"] == DAYS[1]
    assert found["own_30"] == pytest.approx(0.25)
    end = rising[len([d for d in DAYS if d <= DAYS[0] + timedelta(days=30)]) - 1]
    assert found["market_30"] == pytest.approx(end / rising[1] - 1)
    assert found["own_90"] is None  # The market's own prices do not reach that far.


def test_a_stock_nobody_could_buy_has_no_result() -> None:
    found = outcomes(share(quotes(50, 50, 50)), DAYS[2], market(*([1.0] * 60)), (30,))
    assert found == {"bought": None, "own_30": None, "market_30": None, "stopped_30": None}


# Adding up


def finds(*rows: tuple[date, int, float, float]) -> pl.DataFrame:
    schema = {"day": pl.Date, "cik": pl.Int64, "own_30": pl.Float64, "market_30": pl.Float64}
    return pl.DataFrame(rows, schema=schema, orient="row")


TERMS = Terms(date(2015, 1, 2), date(2018, 12, 28), (30,), 20, 10)


def test_costs_come_out_on_the_way_in_and_on_the_way_out() -> None:
    assert summary.after_costs(0.0, 20) == pytest.approx(-0.004, abs=1e-5)
    assert summary.after_costs(0.10, 0) == pytest.approx(0.10)


def test_too_few_finds_are_counted_but_never_averaged() -> None:
    few = finds(*((date(2016, m, 1), m, 0.5, 0.0) for m in range(1, 10)))
    assert stat(few, 30, TERMS) == Stat(days=30, count=9)


def test_an_edge_that_luck_could_explain_is_not_called_an_edge() -> None:
    steady = finds(*((date(2015 + i // 12, i % 12 + 1, 5), i, 0.05, 0.01) for i in range(48)))
    won = stat(steady, 30, TERMS)
    assert won.edge == pytest.approx(0.0358, abs=1e-4)
    assert won.low == won.high == won.edge

    # Drawn once and kept: tidy ups and downs would cancel out inside every run of months.
    swings = np.random.default_rng(7).permutation([0.5, -0.45] * 24)
    tossed = stat(steady.with_columns(own_30=pl.Series(swings)), 30, TERMS)
    assert tossed.low is not None
    assert tossed.high is not None
    assert tossed.low < 0 < tossed.high


@pytest.mark.parametrize(
    ("stats", "words"),
    [
        ([Stat(days=30, count=0)], "There were no strikes to judge by."),
        ([Stat(days=30, count=1)], "only one strike to judge by, which is too few"),
        ([Stat(days=30, count=9), FEW], "only 9 strikes to judge by, which is too few"),
        ([Stat(days=30, count=12, edge=0.5)], "too short to tell what 12 strikes owe to luck"),
        ([EVEN, FEW], "The 46 strikes did not reliably beat SPY over 180 days."),
        ([WORSE, EVEN], "did not beat SPY. Over 90 days they trailed it by more than luck"),
        ([BETTER, EVEN], "beat SPY over 30 days by more than luck would explain, but not over 180"),
        ([BETTER, WORSE], "beat SPY over 30 days but trailed it over 90, both by more than luck"),
    ],
)
def test_the_verdict_claims_no_more_than_the_numbers_allow(stats: list[Stat], words: str) -> None:
    group = Group(name="Strikes", stats=tuple(stats))
    assert words in report.verdict(group, "strikes")


def test_the_answer_does_not_say_the_same_thing_twice() -> None:
    def answer(strikes: Stat, finalists: Stat) -> str:
        groups = (
            Group(name="Strikes", stats=(strikes,)), Group(name="Finalists", stats=(finalists,))
        )  # fmt: skip
        return report.answer(made_up("held-out", "x").model_copy(update={"groups": groups}))

    many = EVEN.model_copy(update={"count": 900})
    assert answer(EVEN, many) == (
        "The 46 strikes did not reliably beat SPY over 180 days. "
        "Nor did the 900 finalists they were picked from."
    )
    assert answer(BETTER, many).endswith(
        "The 900 finalists did not reliably beat SPY over 180 days."
    )
    assert answer(FEW, many).startswith("There were only 4 strikes to judge by")


def test_luck_treats_a_cluster_of_finds_as_one_event() -> None:
    """Forty finds in one good month say little more than one find would."""
    rng = np.random.default_rng(5)
    months = np.arange(48)
    values = rng.normal(0.01, 0.1, 48)
    alone = luck(values, months, 48, 30)
    crowd = luck(np.repeat(values, 40), np.repeat(months, 40), 48, 30)
    assert alone == pytest.approx(crowd)
    assert luck(values[:6], months[:6], 6, 30) is None


def test_a_company_counts_once_until_its_cooldown_is_over() -> None:
    first = date(2016, 1, 1)
    days = [first + timedelta(days=d) for d in (0, 7, 89, 90, 97)]
    kept = first_finds(finds(*((d, 1, 0.0, 0.0) for d in days), (days[1], 2, 0.0, 0.0)), 90)
    assert kept.select("day", "cik").rows() == [(days[0], 1), (days[1], 2), (days[3], 1)]


def test_surveys_fall_on_the_last_session_of_each_week() -> None:
    days = survey_days(date(2026, 12, 14), date(2027, 1, 8))
    assert days == [date(2026, 12, 18), date(2026, 12, 24), date(2026, 12, 31), date(2027, 1, 8)]
    assert math.isclose(len(survey_days(date(2013, 1, 1), date(2018, 12, 31))), 313, abs_tol=1)


def test_the_held_out_years_are_scored_once_and_only_after_a_rehearsal(tmp_path: Path) -> None:
    rules = load()
    check_order("development", tmp_path, rules)
    with pytest.raises(StudyError, match="development years first"):
        check_order("held-out", tmp_path, rules)
    made_up("development", "other rules").save(tmp_path / "development.json")
    with pytest.raises(StudyError, match="development years first"):
        check_order("held-out", tmp_path, rules)
    made_up("development", rules.fingerprint()).save(tmp_path / "development.json")
    check_order("held-out", tmp_path, rules)
    made_up("held-out", rules.fingerprint()).save(tmp_path / "held-out.json")
    with pytest.raises(StudyError, match="scored once"):
        check_order("held-out", tmp_path, rules)
    check_order("development", tmp_path, rules)


def test_the_report_shows_every_group_and_every_distance() -> None:
    text = report.markdown(made_up("held-out", "x"))
    assert "| Group | Finds | 30 days | 90 days | 180 days | 365 days |" in text
    row = "| Strikes | 48 | +3.6 (+1.0 to +6.0) | −3.6 (−6.0 to −1.0) | +3.6 (−1.0 to +8.0) |"
    assert f"{row} too few |" in text
    assert "about 1,230 companies" in text
    assert "1,200 were vetoed" in text
    seen = report.quality(made_up("held-out", "x"))
    assert "98.7%" in seen
    assert "2022 −19.5%, 2023 +24.0%" in seen


def test_an_empty_split_changes_nothing() -> None:
    seen = quotes(1, 2, 3)
    assert Share(seen, Splits(np.ones(3)), SESSIONS).adjusted.tolist() == [1, 2, 3]
