"""Turns a strike into an email: HTML for the eye, plain text for everything else."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from assay.alerts.polish import Editor
from assay.alerts.words import bullets, headline
from assay.config import Config
from assay.core_sample.core import in_tenths
from assay.core_sample.plate import describe, plate, to_png
from assay.phrasing import day_text
from assay.record import Specimen

_IMAGE_WIDTH = 1088  # Twice its display size, so it stays sharp on a phone.
_MAX_SOURCES = 4


@dataclass(frozen=True, slots=True)
class InlineImage:
    content_id: str
    file_name: str
    png: bytes


@dataclass(frozen=True, slots=True)
class Email:
    subject: str
    html: str
    text: str
    images: tuple[InlineImage, ...]
    key: str  # The same email always carries the same key, so a provider can spot a repeat.


@lru_cache(maxsize=1)
def _templates() -> Environment:
    env = Environment(
        loader=PackageLoader("assay.alerts"),
        autoescape=select_autoescape(["html.j2"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["day"] = day_text
    return env


def subject(s: Specimen, *, test: bool = False) -> str:
    line = f"ASSAY strike: {s.ticker}, {headline(s)}"
    return f"[TEST] {line}" if test else line


def compose(
    s: Specimen,
    *,
    price: float,
    on: date,
    config: Config,
    site: str,
    key: str,
    editor: Editor | None = None,
    test: bool = False,
) -> Email:
    """Write the alert. ``price`` appears here and nowhere public, as its licence requires."""
    title = f"Core sample for {s.name} ({s.ticker})"
    core = s.core()
    picture = plate(
        core, title=title, strong_at=lambda name: config.layers[name].strong,
        bar=config.strike.min_grade,
    )  # fmt: skip
    line = subject(s, test=test)
    words = {
        "s": s,
        "subject": line,
        "price": f"${price:,.2f}",
        "grade": in_tenths(s.grade),
        "bar": f"{config.strike.min_grade:g}",
        "session": f"{on:%A} {on.day} {on:%B %Y}",
        "picture": describe(core, title),
        "bullets": bullets(s, editor),
        "sources": s.sources[:_MAX_SOURCES],
        "evidence_url": f"{site.rstrip('/')}/specimens/{s.id}/",
        "test": test,
    }
    return Email(
        subject=line,
        html=_templates().get_template("strike.html.j2").render(words),
        text=_templates().get_template("strike.txt.j2").render(words),
        images=(InlineImage("core-sample", f"{s.id}.png", to_png(picture, _IMAGE_WIDTH)),),
        key=key,
    )
