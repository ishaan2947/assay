"""The permanent record on disk: one folder that every run reads and extends.

It lives on its own branch, apart from the code, so it survives between runs and its history can be
inspected by anyone.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pydantic import BaseModel

from assay.config import Config
from assay.ops.ledger import Ledger
from assay.ops.outbox import Outbox
from assay.ops.shadow import Mode
from assay.record import Run, Specimen

#: A finalist that stays one keeps its page for this long, unless its verdict changes.
_FRESH_DAYS = 28
_BIG_CHANGE = 5.0  # In grade points.


def _write(path: Path, record: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json(indent=1) + "\n", encoding="utf-8", newline="\n")


def _outcome(specimen: Specimen) -> tuple[bool, tuple[str, ...]]:
    return specimen.struck, tuple(sorted(r.test for r in specimen.vetoes))


class State:
    """Everything ASSAY remembers."""

    def __init__(self, folder: Path, config: Config) -> None:
        self.folder = folder
        self.ledger = Ledger.load(folder / "ledger.jsonl")
        self.outbox = Outbox.load(folder / "outbox.jsonl", config.alerts)
        mode = folder / "mode.json"
        self.mode = Mode.model_validate_json(mode.read_text("utf-8")) if mode.exists() else Mode()
        self.runs = {
            run.session: run
            for path in sorted(folder.glob("runs/*/*.json"))
            for run in [Run.model_validate_json(path.read_text("utf-8"))]
        }
        self.specimens = {
            specimen.id: specimen
            for path in sorted(folder.glob("specimens/*.json"))
            for specimen in [Specimen.model_validate_json(path.read_text("utf-8"))]
        }

    def save(self) -> None:
        self.ledger.save(self.folder / "ledger.jsonl")
        self.outbox.save(self.folder / "outbox.jsonl")
        _write(self.folder / "mode.json", self.mode)

    def record_run(self, run: Run) -> None:
        self.runs[run.session] = run
        _write(self.folder / "runs" / f"{run.session:%Y}" / f"{run.session}.json", run)

    def catalogue(self, new: Specimen) -> Specimen:
        """File a finalist, or return the page that already covers it.

        A stock can stay a finalist for weeks. It gets one page, and a new one only when a month
        has passed, its verdict has changed or its grade has moved a long way.
        """
        earlier = [
            s for s in self.specimens.values() if s.cik == new.cik and s.session < new.session
        ]
        last = max(earlier, key=lambda s: s.session, default=None)
        if (
            last is not None
            and (new.session - last.session).days < _FRESH_DAYS
            and _outcome(new) == _outcome(last)
            and abs(new.grade - last.grade) < _BIG_CHANGE
        ):
            return last
        self.specimens[new.id] = new
        _write(self.folder / "specimens" / f"{new.id}.json", new)
        return new

    @property
    def latest_healthy(self) -> Run | None:
        return next((self.runs[d] for d in sorted(self.runs, reverse=True) if self.runs[d].healthy),
                    None)  # fmt: skip

    @property
    def opened(self) -> date | None:
        """The first session ever assayed."""
        return min((d for d, run in self.runs.items() if run.healthy), default=None)
