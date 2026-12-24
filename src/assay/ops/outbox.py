"""The outbox: the only route to an email, and the place every anti-spam rule is enforced.

An alert is *reserved* first and that reservation is saved before anything is sent. A rerun finds
the reservation and either finishes the same email under the same key or, if it can no longer be
sure the first attempt failed, gives up. A crash can cost an email but never repeat one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict

from assay.config import Alerts

Status = Literal["reserved", "attempted", "sent", "abandoned"]

#: Email providers forget an idempotency key after a day. Stop well short of that.
RETRY_WINDOW = timedelta(hours=20)


class Letter(BaseModel):
    """One alert. Holds no address and no message text, because this file is public."""

    model_config = ConfigDict(extra="forbid")

    strike_id: str
    ticker: str
    session: date
    status: Status
    reserved_at: datetime
    settled_at: datetime | None = None
    receipt: str | None = None

    @property
    def key(self) -> str:
        """What the provider uses to recognise a repeat of the same email."""
        return f"assay-strike-{self.strike_id}"


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why an alert was held back."""

    reason: str


@dataclass(slots=True)
class Outbox:
    rules: Alerts
    letters: list[Letter] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path, rules: Alerts) -> Self:
        if not path.exists():
            return cls(rules)
        lines = path.read_text(encoding="utf-8").splitlines()
        return cls(rules, [Letter.model_validate_json(line) for line in lines if line.strip()])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(
            json.dumps(letter.model_dump(mode="json"), sort_keys=True) + "\n"
            for letter in self.letters
        )
        path.write_text(text, encoding="utf-8", newline="\n")

    def refusal(self, strike_id: str, ticker: str, session: date) -> Refusal | None:
        """The rule that forbids this alert, or None if it may go out.

        Every reservation counts, even one that was abandoned, because it may have been delivered.
        """
        if any(letter.strike_id == strike_id for letter in self.letters):
            return Refusal("already alerted")
        today = [letter for letter in self.letters if letter.session == session]
        if len(today) >= self.rules.max_per_day:
            return Refusal(f"daily limit of {self.rules.max_per_day} reached")
        recent = [x for x in self.letters if abs((session - x.session).days) < 30]
        if len(recent) >= self.rules.max_per_30_days:
            return Refusal(f"limit of {self.rules.max_per_30_days} in 30 days reached")
        cooldown = self.rules.ticker_cooldown_days
        if any(
            letter.ticker == ticker and abs((session - letter.session).days) < cooldown
            for letter in self.letters
        ):
            return Refusal(f"{ticker} was alerted in the last {cooldown} days")
        return None

    def reserve(
        self, strike_id: str, ticker: str, session: date, now: datetime
    ) -> Letter | Refusal:
        refusal = self.refusal(strike_id, ticker, session)
        if refusal:
            return refusal
        letter = Letter(
            strike_id=strike_id,
            ticker=ticker,
            session=session,
            status="reserved",
            reserved_at=now.astimezone(UTC),
        )
        self.letters.append(letter)
        return letter

    @property
    def waiting(self) -> list[Letter]:
        """Letters that have not been settled one way or the other."""
        return [x for x in self.letters if x.status in ("reserved", "attempted")]

    def deliverable(self, now: datetime, *, provider_deduplicates: bool) -> list[Letter]:
        """Letters it is safe to send now. Anything doubtful is abandoned instead."""
        ready = []
        for letter in self.waiting:
            too_old = now - letter.reserved_at > RETRY_WINDOW
            uncertain = letter.status == "attempted" and not provider_deduplicates
            if too_old or uncertain:
                self.settle(letter, "abandoned", now)
            else:
                ready.append(letter)
        return ready

    def settle(
        self, letter: Letter, status: Status, now: datetime, receipt: str | None = None
    ) -> None:
        letter.status = status
        letter.settled_at = now.astimezone(UTC) if status != "attempted" else None
        letter.receipt = receipt
