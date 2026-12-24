"""Failures become one tidy issue that closes itself."""

from __future__ import annotations

import json
import subprocess
import sys
from itertools import pairwise
from typing import Any

import pytest

from assay.ops import issues


class GitHub:
    """Remembers issues the way GitHub would."""

    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []
        self.comments: list[str] = []

    def __call__(self, *args: str, text: str | None = None) -> str:
        given = dict(pairwise(args))
        match args[:2]:
            case ("issue", "list"):
                found = [i for i in self.issues if i["open"] and i["label"] == given["--label"]]
                return json.dumps(found[:1])
            case ("issue", "create"):
                self.issues.append(
                    {"number": len(self.issues) + 1, "title": given["--title"], "body": text,
                     "label": given["--label"], "open": True}
                )  # fmt: skip
            case ("issue", "comment"):
                self.comments.append(text or "")
            case ("issue", "edit"):
                self._find(args[2])["title"] = given["--title"]
            case ("issue", "close"):
                self._find(args[2])["open"] = False
                self.comments.append(given["--comment"])
            case ("label", "create"):
                pass
            case _:
                raise AssertionError(args)
        return ""

    def _find(self, number: str) -> dict[str, Any]:
        return next(i for i in self.issues if i["number"] == int(number))

    @property
    def open(self) -> list[dict[str, Any]]:
        return [i for i in self.issues if i["open"]]


def night(day: str = "23 Dec 2026", problems: str = "", **more: Any) -> dict[str, Any]:
    outputs = {"day": day, "problems": problems, "outcome": "failure" if problems else "success"}
    return {
        "survey": {"result": "success", "outputs": outputs | more},
        "publish": {"result": "success", "outputs": {}},
        "alert": {"result": "skipped", "outputs": {}},
    }


@pytest.fixture
def github() -> GitHub:
    return GitHub()


def report(github: GitHub, needs: dict[str, Any], *, simulated: bool = False) -> None:
    issues.report(needs, issues.Desk(github, "https://log.example"), simulated=simulated)


def test_a_good_night_is_silent(github: GitHub) -> None:
    report(github, night())
    assert github.issues == []


def test_a_failure_opens_one_issue_with_the_reason_and_the_log(github: GitHub) -> None:
    report(github, night(problems="alpaca: HTTP 503\nOnly 12 stocks could be drilled."))
    (issue,) = github.open
    assert issue["title"] == "The survey for 23 Dec 2026 did not finish"
    assert "- alpaca: HTTP 503\n- Only 12 stocks" in issue["body"]
    assert "(https://log.example)" in issue["body"]


def test_retries_of_the_same_night_do_not_pile_up(github: GitHub) -> None:
    for _ in range(3):
        report(github, night(problems="alpaca: HTTP 503"))
    assert len(github.issues) == 1
    assert github.comments == []


def test_another_bad_night_is_added_to_the_open_issue(github: GitHub) -> None:
    report(github, night(problems="alpaca: HTTP 503"))
    report(github, night("24 Dec 2026", problems="SEC EDGAR: HTTP 500"))
    (issue,) = github.issues
    assert issue["title"] == "The survey for 24 Dec 2026 did not finish"
    assert "SEC EDGAR: HTTP 500" in github.comments[0]


def test_the_next_good_run_closes_it(github: GitHub) -> None:
    report(github, night(problems="alpaca: HTTP 503"))
    report(github, night())
    assert github.open == []
    assert "The survey for 23 Dec 2026 is complete." in github.comments[-1]


def test_a_simulated_failure_is_reported_and_says_what_it_is(github: GitHub) -> None:
    report(github, night(problems="alpaca: simulated"), simulated=True)
    assert github.open[0]["title"].startswith("Simulated failure: the survey for 23 Dec 2026")
    assert "Nothing is wrong." in github.open[0]["body"]


@pytest.mark.parametrize("job", ["survey", "publish", "alert"])
def test_a_job_that_died_without_a_word_is_still_reported(github: GitHub, job: str) -> None:
    needs = night()
    needs[job] = {"result": "failure", "outputs": {}}
    report(github, needs)
    assert f"The {job} job ended with: failure." in github.open[0]["body"]


def test_a_step_that_died_without_a_word_is_still_reported(github: GitHub) -> None:
    report(github, night(outcome="failure"))
    assert "stopped without saying why" in github.open[0]["body"]


def test_a_trial_that_was_not_passed_gets_its_own_issue_until_it_is(github: GitHub) -> None:
    why = "7 of the last 10 scheduled runs were healthy, and 90% is needed."
    for _ in range(3):
        report(github, night(trial_problems=why))
    (issue,) = github.open
    assert issue["title"] == "Still in shadow mode: the trial has not been passed"
    assert why in issue["body"]
    report(github, night(went_live="12 Jan 2027"))
    assert github.open == []
    assert "Alerts go live on 12 Jan 2027." in github.comments[-1]


def test_it_runs_with_nothing_installed() -> None:
    """The workflow calls it with the system's Python, before or after any failed install."""
    code = "import runpy, sys; runpy.run_path(sys.argv[1], run_name='check')"
    subprocess.run([sys.executable, "-I", "-S", "-c", code, issues.__file__], check=True)  # noqa: S603
