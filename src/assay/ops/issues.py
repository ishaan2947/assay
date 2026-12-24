"""Reports trouble as GitHub issues, so that an email from ASSAY can only ever mean a strike.

Runs as a plain script with nothing installed, because a failed installation is one of the things it
has to be able to report:

    NEEDS='{"survey": {"result": "failure", "outputs": {...}}}' python3 -I issues.py

There is at most one open issue of each kind. It is closed by the next run that puts things right.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from typing import Any

Gh = Callable[..., str]

FAILED = ("survey-failed", "b3412a", "A run did not finish. Closed by the next one that does.")
TRIAL = ("shadow-trial", "c99a1b", "The trial has not been passed, so alerts are still off.")


def gh(*args: str, text: str | None = None) -> str:
    done = subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        input=text, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    if done.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1]} failed: {done.stderr.strip()}")
    return done.stdout


def problems(needs: Mapping[str, Any]) -> list[str]:
    """Everything that went wrong, whether a job explained itself or simply died."""
    found = []
    for name, job in needs.items():
        said = [x for x in str(job.get("outputs", {}).get("problems", "")).splitlines() if x]
        found += said
        if job["result"] not in ("success", "skipped") and not said:
            found.append(f"The {name} job ended with: {job['result']}.")
        elif job.get("outputs", {}).get("outcome") == "failure" and not said:
            found.append(f"The {name} step stopped without saying why. Its log will.")
    return found


class Desk:
    """The repository's issues, one kind at a time."""

    def __init__(self, run: Gh, link: str) -> None:
        self._gh, self._link = run, link

    def _open(self, label: str) -> dict[str, Any] | None:
        found = json.loads(
            self._gh("issue", "list", "--label", label, "--state", "open",
                     "--json", "number,title,body", "--limit", "1")
        )  # fmt: skip
        return found[0] if found else None

    def raise_issue(self, kind: tuple[str, str, str], title: str, body: str) -> None:
        """Open an issue, or add to the one that is open unless it already says this."""
        label, colour, about = kind
        body = f"{body}\n\n[The run's log]({self._link})"
        found = self._open(label)
        if found is None:
            self._gh("label", "create", label, "--color", colour, "--description", about, "--force")
            self._gh("issue", "create", "--title", title, "--label", label, "--body-file", "-",
                     text=body)  # fmt: skip
        elif found["title"] != title:
            self._gh("issue", "comment", str(found["number"]), "--body-file", "-",
                     text=f"**{title}**\n\n{body}")  # fmt: skip
            self._gh("issue", "edit", str(found["number"]), "--title", title)

    def settle(self, kind: tuple[str, str, str], words: str) -> None:
        """Close the open issue of this kind, if there is one."""
        found = self._open(kind[0])
        if found is not None:
            self._gh("issue", "close", str(found["number"]), "--comment",
                     f"{words} [The run's log]({self._link})")  # fmt: skip


def report(needs: Mapping[str, Any], desk: Desk, *, simulated: bool = False) -> list[str]:
    """Bring the issues into line with what just happened. Returns what is wrong."""
    survey = needs.get("survey", {}).get("outputs", {})
    day, wrong = survey.get("day") or "the latest session", problems(needs)
    if wrong:
        words = "\n".join(f"- {p}" for p in wrong)
        prefix = "Simulated failure: the" if simulated else "The"
        note = (
            "Somebody asked for this failure, to check that failures get reported. "
            "Nothing is wrong.\n\n"
            if simulated
            else "Nothing was emailed and the ledger is untouched. "
            "The next scheduled run will try again, and will close this issue if it succeeds.\n\n"
        )
        desk.raise_issue(FAILED, f"{prefix} survey for {day} did not finish", note + words)
    elif survey:
        desk.settle(FAILED, f"The survey for {day} is complete.")
    trial = [x for x in str(survey.get("trial_problems", "")).splitlines() if x]
    if trial:
        words = "\n".join(f"- {p}" for p in trial)
        desk.raise_issue(
            TRIAL,
            "Still in shadow mode: the trial has not been passed",
            "The 14-day trial is over, but alerts stay off until the last 14 days look like this: "
            "at least 90% of the scheduled runs healthy, and no two missed in a row. ASSAY checks "
            f"again after every run and goes live by itself.\n\n{words}",
        )
    elif survey.get("went_live"):
        desk.settle(TRIAL, f"The trial has been passed. Alerts go live on {survey['went_live']}.")
    return wrong


def main() -> int:
    link = "{GITHUB_SERVER_URL}/{GITHUB_REPOSITORY}/actions/runs/{GITHUB_RUN_ID}".format(
        **os.environ
    )
    wrong = report(
        json.loads(os.environ["NEEDS"]),
        Desk(gh, link),
        simulated=os.environ.get("SIMULATED") == "true",
    )
    print("\n".join(wrong) or "Nothing went wrong.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
