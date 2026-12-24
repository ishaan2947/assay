"""The workflows: when they run, what they may touch, and what they are given."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from assay.market_calendar import (
    NEW_YORK,
    is_session,
    latest_completed_session,
    sessions_between,
)

ROOT = Path(__file__).parents[2]
FILES = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
WORKFLOWS: dict[str, dict[Any, Any]] = {
    path.stem: yaml.safe_load(path.read_text("utf-8")) for path in FILES
}
TEXT = {path.stem: path.read_text("utf-8") for path in FILES}


def steps(workflow: dict[Any, Any]) -> Iterator[dict[str, Any]]:
    for job in workflow["jobs"].values():
        yield from job.get("steps", [])


@pytest.mark.parametrize("name", WORKFLOWS)
def test_every_action_is_pinned_to_an_exact_commit(name: str) -> None:
    for used in re.findall(r"uses: (\S+)", TEXT[name]):
        assert used.startswith("./") or re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", used), used


@pytest.mark.parametrize("name", WORKFLOWS)
def test_nothing_from_outside_is_pasted_into_a_script(name: str) -> None:
    """Values reach scripts as environment variables, so none can be read as code."""
    assert not [s["run"] for s in steps(WORKFLOWS[name]) if "${{" in s.get("run", "")]


@pytest.mark.parametrize("name", WORKFLOWS)
def test_no_workflow_starts_with_more_rights_than_reading(name: str) -> None:
    assert WORKFLOWS[name]["permissions"] in ({}, {"contents": "read"})


def test_every_secret_is_explained_and_every_explained_one_is_used() -> None:
    used = set(re.findall(r"\{\{ secrets\.(\w+)", "".join(TEXT.values())))
    explained = set(re.findall(r"^(\w+)=", (ROOT / ".env.example").read_text("utf-8"), re.M))
    assert used == explained


def test_the_example_holds_no_values() -> None:
    lines = (ROOT / ".env.example").read_text("utf-8").splitlines()
    assert [x for x in lines if re.match(r"\w+=.", x)] == ["SMTP_PORT=587"]


def test_the_record_is_saved_before_any_alert_can_leave() -> None:
    survey = WORKFLOWS["survey"]["jobs"]
    names = [s.get("name") for s in survey["survey"]["steps"]]
    assert names.index("Save the record") > names.index("Survey the market")
    # The alert job needs the survey job to have succeeded, saving included.
    assert "survey" in survey["alert"]["needs"]
    assert "needs.survey.result == 'success'" in survey["alert"]["if"]
    assert "--checkpoint" in survey["alert"]["steps"][-2]["run"]


# The schedule

SLOTS = WORKFLOWS["survey"][True]["schedule"]  # YAML reads the key "on" as true.
NAMES = {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5}  # Cron counts Monday as 1, Python as 0.


def firings(day: date) -> list[datetime]:
    """When the schedule fires on ``day``, by the New York clock."""
    out = []
    for slot in SLOTS:
        minute, hour, _, _, weekdays = slot["cron"].split()
        first, last = (NAMES[int(n)] for n in weekdays.split("-"))
        if first <= day.weekday() <= last:
            out.append(datetime.combine(day, time(int(hour), int(minute)), NEW_YORK))
    return out


def test_the_schedule_follows_the_new_york_clock() -> None:
    assert {slot["timezone"] for slot in SLOTS} == {"America/New_York"}


def test_every_session_for_two_years_gets_four_chances() -> None:
    """Holidays, early closes and both clock changes included."""
    start, end = date(2027, 1, 1), date(2028, 12, 31)
    chances: Counter[date] = Counter()
    day = start
    while day <= end + timedelta(days=1):
        chances.update(latest_completed_session(at, 30) for at in firings(day))
        day += timedelta(days=1)
    sessions = sessions_between(start, end)
    assert min(chances[s] for s in sessions) >= 4
    assert all(is_session(s) for s in chances)


def test_a_run_that_github_starts_hours_late_still_works_the_right_session() -> None:
    session = date(2027, 3, 12)  # The Friday before the clocks go forward.
    first = datetime.combine(session, time(22, 52), NEW_YORK)
    for hours in (0, 1, 5, 11, 30, 60):
        assert latest_completed_session(first + timedelta(hours=hours), 30) == session
