"""Shadow mode: a trial that ASSAY has to pass before it may send a single email.

For the first two weeks strikes are logged and nobody is told. The switch to live is earned by
scheduled runs that turned up and passed their data checks. Runs started by hand never count.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from pydantic import BaseModel, ConfigDict

from assay.config import Shadow
from assay.market_calendar import next_session, sessions_between
from assay.phrasing import day_text
from assay.record import Run
from assay.record import RunMode as ModeName


class Mode(BaseModel):
    """Whether alerts may go out, and since when."""

    model_config = ConfigDict(extra="forbid")

    trial_since: date | None = None  # The first scheduled run.
    live_since: date | None = None

    def on(self, session: date) -> ModeName:
        return "live" if self.live_since and session >= self.live_since else "shadow"

    def earliest_live(self, rules: Shadow) -> date | None:
        """The first session that could be live if every remaining run is healthy."""
        if self.live_since or self.trial_since is None:
            return self.live_since
        return next_session(self.trial_since + timedelta(days=rules.days))


@dataclass(frozen=True, slots=True)
class Review:
    """The verdict on the trial so far."""

    due: bool  # Whether the trial has run long enough to be judged at all.
    problems: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return self.due and not self.problems


def _listed(days: list[date]) -> str:
    return ", ".join(day_text(day, year=False) for day in days)


def review(mode: Mode, runs: Mapping[date, Run], today: date, rules: Shadow) -> Review:
    """Judge the scheduled runs of the last ``rules.days`` days, up to and including ``today``."""
    if mode.trial_since is None or (today - mode.trial_since).days < rules.days:
        return Review(due=False, problems=())
    start = max(mode.trial_since, today - timedelta(days=rules.days))
    expected = sessions_between(start, today)
    missed = [d for d in expected if d not in runs or not runs[d].healthy_on_schedule]
    problems = []
    healthy = len(expected) - len(missed)
    if not expected or healthy / len(expected) < rules.min_healthy_share:
        problems.append(
            f"{healthy} of the last {len(expected)} scheduled runs were healthy, and "
            f"{rules.min_healthy_share:.0%} is needed. Missed or failed: {_listed(missed)}."
        )
    streak: list[date] = []
    longest: list[date] = []
    for day in expected:
        streak = [*streak, day] if day in missed else []
        longest = max(longest, streak, key=len)
    if len(longest) > rules.max_consecutive_misses:
        problems.append(f"{len(longest)} scheduled runs in a row failed: {_listed(longest)}.")
    if today in missed:
        problems.append(f"The scheduled run for {day_text(today, year=False)} was not healthy.")
    return Review(due=True, problems=tuple(problems))
