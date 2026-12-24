"""Builds the public website from the permanent record. The same record gives the same pages."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from markupsafe import Markup

from assay.config import LAYER_NAMES, Config
from assay.core_sample.banner import CARD, nameplate
from assay.core_sample.core import in_tenths
from assay.core_sample.lettering import FONT_DIR
from assay.core_sample.lithology import ROCKS
from assay.core_sample.plate import describe, plate, to_png
from assay.market_calendar import NEW_YORK
from assay.ops.state import State
from assay.phrasing import day_text, listed, percent
from assay.record import Specimen
from assay.research import report
from assay.site import figures, ground, labels, views

_STATIC = Path(__file__).parent / "static"
_FONTS = ("assay-engraved-regular.woff2", "assay-engraved-wide.woff2", "national-park.woff2")
_RECENT_HOLES = (60, 26)  # How many sessions the history shows on a wide screen and a narrow one.
_WORTH_CHARTING = 5  # Sessions. Fewer say nothing about how rare a strike is.


@dataclass(frozen=True, slots=True)
class Edition:
    """Where the site is published, and whether its market is an invented one."""

    url: str
    repository: str
    demo: bool = False

    @classmethod
    def from_environment(cls) -> Edition:
        name = os.environ.get("GITHUB_REPOSITORY", "ishaan2947/assay")
        owner, _, project = name.partition("/")
        url = os.environ.get("SITE_URL") or f"https://{owner.lower()}.github.io/{project}/"
        return cls(url=url.rstrip("/") + "/", repository=f"https://github.com/{name}")

    @property
    def path(self) -> str:
        """The part of the address after the host, which the 404 page needs."""
        return re.sub(r"^https?://[^/]+", "", self.url)


def _long_day(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B %Y}"


def _new_york(moment: datetime) -> str:
    local = moment.astimezone(NEW_YORK)
    hour = local.hour % 12 or 12
    return f"{day_text(local.date())}, {hour}:{local:%M} {'am' if local.hour < 12 else 'pm'}"


def _signed(share: float) -> str:
    """A return, to the whole percent, with a proper minus sign."""
    points = round(share * 100)
    return f"{'+' if points > 0 else '−' if points < 0 else ''}{abs(points)}%"


def _counted(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _spelled(n: int) -> str:
    words = ["None", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]
    return words[n] if n < len(words) else f"{n:,}"


def _size_of(picture: str) -> Markup:
    """An SVG's own size as attributes, so the page keeps its shape while the picture loads."""
    found = re.search(r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ([\d.]+)"', picture)
    if not found:
        raise ValueError("this picture has no size")
    w, h = (round(float(v)) for v in found.groups())
    return Markup(f' width="{w}" height="{h}"')  # noqa: S704 - two whole numbers


def _version() -> str:
    """Changes whenever the style or script does, so browsers never mix an old one with a new."""
    digest = hashlib.sha256()
    for name in ("site.css", "site.js"):
        digest.update((_STATIC / name).read_bytes())
    return digest.hexdigest()[:8]


def _templates(edition: Edition) -> Environment:
    env = Environment(
        loader=PackageLoader("assay.site"),
        autoescape=select_autoescape(["html.j2"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters |= {
        "day": day_text,
        "long_day": _long_day,
        "new_york": _new_york,
        "tenths": in_tenths,
        "percent": percent,
        "signed": _signed,
        "listed": listed,
    }
    env.globals |= {
        "edition": edition,
        "version": _version(),
        "counted": _counted,
        "spelled": _spelled,
        "reading": labels.reading,
        "answer": report.answer,
        "points": report.points,
        "LAYERS": labels.LAYERS,
        "EVIDENCE": labels.EVIDENCE,
        "ACID": labels.ACID,
        "KEY": labels.KEY,
        "ROCKS": ROCKS,
        "BEDROCK_FIRST": tuple(reversed(LAYER_NAMES)),
        "SURFACE_FIRST": LAYER_NAMES,
    }
    return env


def _draw_specimen(config: Config, specimen: Specimen) -> tuple[str, str, str]:
    """The slow part of a specimen's page: its core lying in the tray, and its full plate."""
    spec, bar = specimen.core(), config.strike.min_grade
    title = f"Core sample for {specimen.name} ({specimen.ticker})"
    return (
        specimen.id,
        figures.lying_core(spec, bar),
        plate(spec, title=title, strong_at=lambda name: config.layers[name].strong, bar=bar),
    )


def _drawings(specimens: Iterable[Specimen], config: Config) -> list[tuple[str, str, str]]:
    jobs, draw = list(specimens), partial(_draw_specimen, config)
    if len(jobs) < 40:
        return [draw(job) for job in jobs]
    with ProcessPoolExecutor(max_workers=os.cpu_count()) as pool:
        return list(pool.map(draw, jobs, chunksize=8))


class Site:
    """Writes every page of one edition into a folder."""

    def __init__(
        self,
        state: State,
        config: Config,
        edition: Edition,
        now: datetime,
        trials: views.Trials | None = None,
    ) -> None:
        self.state, self.config, self.edition, self.now = state, config, edition, now
        self.trials = trials
        self.env = _templates(edition)
        self.today = views.new_york_day(now)
        self.status = views.status(state, config)
        self.shared: dict[str, Any] = {
            "config": config,
            "status": self.status,
            "run": state.latest_healthy,
            "now": now,
        }

    def build(self, out: Path) -> None:
        self.out = out
        self._assets()
        self._home()
        self._library()
        self._ledger()
        self._method()
        self._page("404.html", "missing", root=self.edition.path)
        self._pictures()

    def _write(self, path: str, text: str) -> None:
        target = self.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")

    def _page(self, path: str, template: str, *, root: str | None = None, **words: Any) -> None:
        folder = path.removesuffix("index.html")
        here = {
            "root": "../" * path.count("/") if root is None else root,
            "address": self.edition.url + folder,
            "section": folder.split("/")[0],
        }
        page = self.env.get_template(f"{template}.html.j2")
        self._write(path, page.render(self.shared | here | words))

    def _assets(self) -> None:
        for path in _STATIC.iterdir():
            self.out.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, self.out / path.name)
        (self.out / "fonts").mkdir(exist_ok=True)
        for name in _FONTS:
            shutil.copyfile(FONT_DIR / name, self.out / "fonts" / name)
        bar = self.config.strike.min_grade
        self._write("ruler.svg", figures.ruler(bar, 17))
        self._write("ruler-narrow.svg", figures.ruler(bar, 30))
        for layer in LAYER_NAMES:
            self._write(f"rocks/{layer}.svg", figures.rock(layer))
        self._write("rocks/cap.svg", figures.cap(LAYER_NAMES[0]))
        (self.out / "social.png").write_bytes(to_png(nameplate(self.config, CARD), CARD.width))

    def _home(self) -> None:
        run, state = self.state.latest_healthy, self.state
        cores = views.tray(state, run) if run else []
        logged = {s.ticker for s in state.ledger.strikes() if run and s.session == run.session}
        struck = [f for f in run.finalists if f.struck] if run else []
        wide, narrow = _RECENT_HOLES
        bar = self.config.strike.min_grade
        history = views.holes(state, wide)
        words: dict[str, Any] = {
            "silence": views.silence(state, self.today),
            "cores": cores,
            "fresh": [f for f in struck if f.ticker in logged],
            "standing": [f for f in struck if f.ticker not in logged],
            "holes": history if len(history) >= _WORTH_CHARTING else [],
            "strikes": views.entries(state, self.config)[:3],
            "struck_ever": len(state.ledger.strikes()),
            "ground_words": ground.describe(run) if run else "",
        }
        if words["holes"]:
            words["depths_wide"] = figures.depths(history, bar, (1120, 380), 15)
            words["depths_narrow"] = figures.depths(history[-narrow:], bar, (358, 300), 14)
        sizes = {}
        if run:
            for layout in ground.LAYOUTS:
                picture = ground.picture(run, bar, layout)
                self._write(f"ground-{layout.name}.svg", picture)
                sizes[layout.name] = _size_of(picture)
            self._write("data/latest.json", run.model_dump_json(indent=1) + "\n")
        self._page("index.html", "home", sizes=sizes, **words)

    def _library(self) -> None:
        shelf = sorted(self.state.specimens.values(), key=lambda s: (s.session, s.grade, s.ticker))
        shelf.reverse()
        self._page(
            "library/index.html",
            "library",
            cores=[views.Core(s) for s in shelf],
            struck=sum(s.struck for s in shelf),
        )
        for s in shelf:
            others = [o for o in shelf if o.cik == s.cik and o.id != s.id]
            self._page(
                f"specimens/{s.id}/index.html",
                "specimen",
                s=s,
                others=others[:8],
                picture=describe(s.core(), f"Core sample for {s.name}"),
            )
            self._write(f"specimens/{s.id}/specimen.json", s.model_dump_json(indent=1) + "\n")

    def _ledger(self) -> None:
        self._page(
            "ledger/index.html",
            "ledger",
            entries=views.entries(self.state, self.config),
            averages=views.averages(self.state, self.config),
            head=self.state.ledger.head,
            length=len(self.state.ledger.entries),
            opened=self.state.opened,
            sessions=sum(run.healthy for run in self.state.runs.values()),
        )
        lines = "".join(f"{line}\n" for line in self.state.ledger.lines())
        self._write("data/ledger.jsonl", lines)

    def _method(self) -> None:
        words: dict[str, Any] = {"trials": self.trials}
        if self.trials:
            bands, days = self.trials.held_out.bands, self.config.backtest.headline_days
            words["edges_wide"] = figures.edges(bands, days, (720, 330), 17)
            words["edges_narrow"] = figures.edges(bands, days, (340, 300), 14)
        self._page("method/index.html", "method", **words)

    def _pictures(self) -> None:
        latest = self.state.latest_healthy
        plates = {}
        for name, lying, standing in _drawings(self.state.specimens.values(), self.config):
            self._write(f"specimens/{name}/core.svg", lying)
            self._write(f"specimens/{name}/plate.svg", standing)
            plates[name] = standing
        last = day_text(latest.session) if latest else "not run yet"
        self._write("status.svg", figures.badge(self.status.live, last))
        best = self._best_recent()
        if best:
            self._write("latest-core.svg", plates[best.id])
            (self.out / "latest-core.png").write_bytes(to_png(plates[best.id], 1280))

    def _best_recent(self) -> Specimen | None:
        """The best core of the last session that had any, for the pages that show just one."""
        for day in sorted(self.state.runs, reverse=True):
            if self.state.runs[day].finalists:
                return self.state.specimens[self.state.runs[day].finalists[0].specimen]
        return None
