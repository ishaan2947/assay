"""Engraved lettering: text drawn as vector shapes.

Images on GitHub and in email cannot load fonts, so labels are drawn rather than typed. They then
look the same everywhere, and the plain text travels alongside in the image's title and description.
Each letter shape is stored once and reused, which keeps the files small.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

Face = Literal["regular", "wide", "narrow"]
Anchor = Literal["start", "middle", "end"]

FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"


@dataclass(frozen=True, slots=True)
class _Loaded:
    font: TTFont
    cmap: dict[int, str]
    units: int


@lru_cache(maxsize=3)
def _load(face: Face) -> _Loaded:
    font = TTFont(FONT_DIR / f"assay-engraved-{face}.ttf", lazy=False)
    return _Loaded(font, font.getBestCmap(), font["head"].unitsPerEm)


def _glyph(face: Face, char: str) -> str:
    cmap = _load(face).cmap
    return cmap.get(ord(char)) or cmap[ord("?")]


@lru_cache(maxsize=512)
def _shape(face: Face, glyph: str) -> str:
    glyphs = _load(face).font.getGlyphSet()
    pen = SVGPathPen(glyphs, ntos=lambda v: str(round(v)))
    glyphs[glyph].draw(pen)
    return str(pen.getCommands())


def width(text: str, size: float, face: Face = "regular") -> float:
    """Drawn width of ``text`` at ``size``."""
    loaded = _load(face)
    metrics = loaded.font["hmtx"]
    return float(sum(metrics[_glyph(face, c)][0] for c in text) * size / loaded.units)


def shorten(text: str, size: float, room: float, face: Face = "regular") -> str:
    """Trim ``text`` to fit ``room``, ending in an ellipsis when it had to be cut."""
    if width(text, size, face) <= room:
        return text
    while text and width(f"{text}…", size, face) > room:
        text = text[:-1]
    return f"{text.rstrip(' ,;:')}…"


class Engraver:
    """Collects lines of text and writes them out as one block of SVG."""

    def __init__(self, uid: str) -> None:
        self._uid = uid
        self._shapes: dict[tuple[Face, str], str] = {}
        self._lines: list[str] = []

    def write(
        self,
        text: str,
        x: float,
        y: float,
        size: float,
        colour: str,
        *,
        face: Face = "regular",
        anchor: Anchor = "start",
    ) -> None:
        """Engrave ``text`` with its baseline at ``y``."""
        loaded = _load(face)
        scale = size / loaded.units
        x -= width(text, size, face) * {"start": 0.0, "middle": 0.5, "end": 1.0}[anchor]
        advance = 0
        uses = []
        for char in text:
            glyph = _glyph(face, char)
            if _shape(face, glyph):
                key = self._shapes.setdefault((face, glyph), f"{self._uid}{len(self._shapes)}")
                uses.append(f'<use href="#{key}" x="{advance}"/>')
            advance += loaded.font["hmtx"][glyph][0]
        self._lines.append(
            f'<g fill="{colour}" transform="translate({x:.1f} {y:.1f}) '
            f'scale({scale:.4f} {-scale:.4f})">{"".join(uses)}</g>'
        )

    def svg(self) -> str:
        shapes = "".join(
            f'<path id="{key}" d="{_shape(face, glyph)}"/>'
            for (face, glyph), key in self._shapes.items()
        )
        return f"<defs>{shapes}</defs>{''.join(self._lines)}"
