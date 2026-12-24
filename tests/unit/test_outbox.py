from __future__ import annotations

import itertools
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from assay.config import load
from assay.ops.outbox import Letter, Outbox, Refusal

RULES = load().alerts
DAY = date(2026, 3, 2)
NOW = datetime(2026, 3, 2, 22, 0, tzinfo=UTC)


def outbox() -> Outbox:
    return Outbox(RULES)


def ask(box: Outbox, ticker: str, day: date) -> Letter | Refusal:
    return box.reserve(f"{day}-{ticker}", ticker, day, NOW)


def test_one_alert_a_day() -> None:
    box = outbox()
    assert isinstance(ask(box, "AAA", DAY), Letter)
    refused = ask(box, "BBB", DAY)
    assert isinstance(refused, Refusal)
    assert "daily limit" in refused.reason


def test_two_alerts_in_any_thirty_days() -> None:
    box = outbox()
    ask(box, "AAA", DAY)
    ask(box, "BBB", DAY + timedelta(days=10))
    third = ask(box, "CCC", DAY + timedelta(days=29))
    assert isinstance(third, Refusal)
    assert "30 days" in third.reason
    assert isinstance(ask(box, "CCC", DAY + timedelta(days=30)), Letter)


def test_ninety_days_between_alerts_for_a_ticker() -> None:
    box = outbox()
    ask(box, "AAA", DAY)
    early = ask(box, "AAA", DAY + timedelta(days=89))
    assert isinstance(early, Refusal)
    assert "AAA" in early.reason
    assert isinstance(ask(box, "AAA", DAY + timedelta(days=90)), Letter)


@given(
    st.lists(
        st.tuples(st.sampled_from(["AAA", "BBB", "CCC", "DDD"]), st.integers(0, 400)), max_size=80
    )
)
def test_no_sequence_of_requests_can_break_the_limits(asks: list[tuple[str, int]]) -> None:
    box = outbox()
    for ticker, offset in asks:  # Deliberately unsorted: replays and backfills arrive in any order.
        ask(box, ticker, DAY + timedelta(days=offset))
    days = sorted((x.session - DAY).days for x in box.letters)
    for start in range(401):
        assert sum(1 for d in days if d == start) <= 1
        assert sum(1 for d in days if start <= d < start + 30) <= 2
    for ticker in {"AAA", "BBB", "CCC", "DDD"}:
        mine = sorted((x.session - DAY).days for x in box.letters if x.ticker == ticker)
        assert all(b - a >= 90 for a, b in itertools.pairwise(mine))


def test_a_rerun_of_the_same_strike_is_refused() -> None:
    box = outbox()
    ask(box, "AAA", DAY)
    again = ask(box, "AAA", DAY)
    assert isinstance(again, Refusal)
    assert again.reason == "already alerted"


def test_an_interrupted_send_is_retried_only_while_the_provider_remembers_it() -> None:
    box = outbox()
    letter = ask(box, "AAA", DAY)
    assert isinstance(letter, Letter)
    box.settle(letter, "attempted", NOW)
    soon = NOW + timedelta(hours=2)
    assert box.deliverable(soon, provider_deduplicates=True) == [letter]
    late = NOW + timedelta(hours=21)
    assert box.deliverable(late, provider_deduplicates=True) == []
    assert letter.status == "abandoned"


def test_an_interrupted_send_is_never_retried_without_provider_deduplication() -> None:
    box = outbox()
    letter = ask(box, "AAA", DAY)
    assert isinstance(letter, Letter)
    box.settle(letter, "attempted", NOW)
    soon = NOW + timedelta(minutes=1)
    assert box.deliverable(soon, provider_deduplicates=False) == []
    assert letter.status == "abandoned"


def test_an_abandoned_alert_still_uses_up_its_allowance() -> None:
    box = outbox()
    letter = ask(box, "AAA", DAY)
    assert isinstance(letter, Letter)
    box.settle(letter, "abandoned", NOW)
    assert isinstance(ask(box, "BBB", DAY), Refusal)


@pytest.mark.parametrize("status", ["sent", "abandoned"])
def test_settled_letters_are_never_sent_again(status: str) -> None:
    box = outbox()
    letter = ask(box, "AAA", DAY)
    assert isinstance(letter, Letter)
    box.settle(letter, status, NOW, "receipt-1")  # type: ignore[arg-type]
    assert box.deliverable(NOW, provider_deduplicates=True) == []


def test_the_outbox_survives_a_round_trip_without_personal_data(tmp_path: Path) -> None:
    box = outbox()
    ask(box, "AAA", DAY)
    path = tmp_path / "outbox.jsonl"
    box.save(path)
    assert Outbox.load(path, RULES).letters == box.letters
    assert "@" not in path.read_text()
