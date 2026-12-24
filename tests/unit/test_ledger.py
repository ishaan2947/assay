from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from assay.ops.ledger import Ledger, LedgerError, Mark, PublicClose, Strike

DAY = date(2026, 3, 2)


def strike(ticker: str = "ACME", session: date = DAY, mode: str = "live") -> Strike:
    return Strike(
        id=f"{session}-{ticker}",
        session=session,
        ticker=ticker,
        cik=1,
        name="Acme Corp",
        grade=81.5,
        mode=mode,  # type: ignore[arg-type]
        layers={"quality": 90.0},
        reason="four insiders bought",
    )


def test_recording_twice_changes_nothing() -> None:
    ledger = Ledger()
    first = ledger.record_strike(strike(), 90)
    again = ledger.record_strike(strike(session=DAY + timedelta(days=5)), 90)
    assert again == first
    assert len(ledger.entries) == 1


def test_a_ticker_can_strike_again_after_its_cooldown() -> None:
    ledger = Ledger()
    ledger.record_strike(strike(), 90)
    ledger.record_strike(strike(session=DAY + timedelta(days=89)), 90)
    assert len(ledger.strikes()) == 1
    ledger.record_strike(strike(session=DAY + timedelta(days=90)), 90)
    assert len(ledger.strikes()) == 2


def test_a_shadow_strike_does_not_block_a_live_one() -> None:
    ledger = Ledger()
    ledger.record_strike(strike(mode="shadow"), 90)
    ledger.record_strike(strike(session=DAY + timedelta(days=9)), 90)
    assert [s.mode for s in ledger.strikes()] == ["shadow", "live"]


@pytest.mark.parametrize("tamper", ["edit", "delete", "reorder", "insert"])
def test_any_tampering_is_detected(tmp_path: Path, tamper: str) -> None:
    ledger = Ledger()
    for i, ticker in enumerate(("AAA", "BBB", "CCC")):
        ledger.record_strike(strike(ticker, DAY + timedelta(days=i)), 90)
    path = tmp_path / "ledger.jsonl"
    ledger.save(path)
    lines = path.read_text().splitlines()
    if tamper == "edit":
        entry = json.loads(lines[1])
        entry["grade"] = 99.0
        lines[1] = json.dumps(entry)
    elif tamper == "delete":
        del lines[1]
    elif tamper == "reorder":
        lines[0], lines[1] = lines[1], lines[0]
    else:
        lines.insert(1, lines[0])
    path.write_text("\n".join(lines))
    with pytest.raises(LedgerError):
        Ledger.load(path)


def test_a_loser_cannot_be_dropped_when_saving(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    full = Ledger()
    full.record_strike(strike("LOSS"), 90)
    full.record_strike(strike("GAIN"), 90)
    full.save(path)
    flattering = Ledger()
    flattering.record_strike(strike("GAIN"), 90)
    with pytest.raises(LedgerError, match="append-only"):
        flattering.save(path)


def test_results_fall_due_on_schedule_and_are_recorded_once() -> None:
    ledger = Ledger()
    ledger.record_strike(strike(), 90)
    horizons = [30, 90, 180, 365]
    assert ledger.due_marks(DAY + timedelta(days=29), horizons) == []
    assert [d for _, d, _ in ledger.due_marks(DAY + timedelta(days=95), horizons)] == [30, 90]
    mark = Mark(strike().id, 30, DAY + timedelta(days=30), -0.21, 0.03)
    assert ledger.record_mark(mark)
    assert not ledger.record_mark(mark)
    assert [d for _, d, _ in ledger.due_marks(DAY + timedelta(days=95), horizons)] == [90]
    assert ledger.marks()[0].excess == pytest.approx(-0.24)


def test_a_result_needs_a_strike() -> None:
    with pytest.raises(LedgerError, match="no such strike"):
        Ledger().record_mark(Mark("nope", 30, DAY, 0.1, 0.0))


def test_everything_survives_a_round_trip(tmp_path: Path) -> None:
    ledger = Ledger()
    ledger.record_strike(strike(), 90)
    ledger.record_mark(Mark(strike().id, 30, DAY + timedelta(days=30), 0.1, 0.02))
    ledger.record_close(PublicClose(strike().id, "ACME", DAY, 41.2, "cnsfails202603a"))
    assert not ledger.record_close(PublicClose(strike().id, "ACME", DAY, 41.2, "again"))
    path = tmp_path / "ledger.jsonl"
    ledger.save(path)
    loaded = Ledger.load(path)
    assert loaded.entries == ledger.entries
    assert loaded.strikes() == [strike()]
    assert loaded.closes()[0].price == 41.2
