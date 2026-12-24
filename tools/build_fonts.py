"""Build ASSAY's fonts from two open ones (both SIL Open Font License 1.1).

"Assay Engraved" comes from Routed Gothic. Two changes: the numeral 1 gains a flag so that 81 can
never be misread, and the fonts are cut down to the characters ASSAY uses. The licence reserves the
original name, hence the new one. The body text is National Park, cut down but otherwise untouched.

    python tools/build_fonts.py path/to/routed-gothic/dist/ttf path/to/NationalPark[wght].ttf
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from fontTools import subset
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

OUT = Path(__file__).resolve().parents[1] / "src" / "assay" / "assets" / "fonts"
FACES = {"regular": "routed-gothic", "wide": "routed-gothic-wide", "narrow": "routed-gothic-narrow"}
CHARACTERS = "".join(map(chr, range(0x20, 0x7F))) + "–—‘’“”•·×°±÷→←↑↓≤≥§©…½¼"
BODY_CHARACTERS = CHARACTERS + "−" + "".join(map(chr, range(0xA1, 0x180)))


def flag_the_one(font: TTFont) -> None:
    glyphs = font.getGlyphSet()
    recorder = DecomposingRecordingPen(glyphs)
    glyphs["one"].draw(recorder)
    pen = TTGlyphPen(None)
    recorder.replay(pen)

    stem = font["glyf"]["one"]
    stroke = stem.xMax - stem.xMin
    r = stroke / 2
    # A stroke from the top of the stem, down and to the left, ending in the same round tip.
    x0, y0 = (stem.xMin + stem.xMax) / 2, stem.yMax - r
    angle = math.radians(218)
    length = stem.yMax * 0.31
    ux, uy = math.cos(angle), math.sin(angle)
    px, py = -uy, ux
    x1, y1 = x0 + ux * length, y0 + uy * length

    def at(x: float, y: float, along: float, across: float) -> tuple[int, int]:
        return round(x + ux * along + px * across), round(y + uy * along + py * across)

    # Clockwise, to match the winding of the stem.
    pen.moveTo(at(x0, y0, 0, r))
    pen.qCurveTo(at(x0, y0, -r, r), at(x0, y0, -r, 0))
    pen.qCurveTo(at(x0, y0, -r, -r), at(x0, y0, 0, -r))
    pen.lineTo(at(x1, y1, 0, -r))
    pen.qCurveTo(at(x1, y1, r, -r), at(x1, y1, r, 0))
    pen.qCurveTo(at(x1, y1, r, r), at(x1, y1, 0, r))
    pen.closePath()
    glyph = pen.glyph()
    glyph.recalcBounds(font["glyf"])

    # Give the wider glyph the same side bearings the stem had.
    advance, bearing = font["hmtx"]["one"]
    shift = bearing - glyph.xMin
    glyph.coordinates.translate((shift, 0))
    glyph.recalcBounds(font["glyf"])
    font["glyf"]["one"] = glyph
    font["hmtx"]["one"] = (advance + shift, bearing)


def rename(font: TTFont, face: str) -> None:
    family = "Assay Engraved" if face == "regular" else f"Assay Engraved {face.title()}"
    names = font["name"]
    for name_id, text in {
        1: family,
        2: "Regular",
        3: f"{family} 1.0",
        4: family,
        5: "Version 1.0",
        6: family.replace(" ", ""),
        10: "Derived from an engraving typeface by Darren Embry. See the bundled licence.",
        13: "SIL Open Font License, Version 1.1",
        14: "https://openfontlicense.org",
    }.items():
        names.setName(text, name_id, 3, 1, 0x409)
        names.setName(text, name_id, 1, 0, 0)
    for name_id in (16, 17, 18, 21, 22):
        names.removeNames(nameID=name_id)


def cut_body_font(source: Path) -> None:
    font = TTFont(source, lazy=False)
    options = subset.Options(layout_features=["kern", "mark", "tnum", "ccmp"], hinting=False)
    cutter = subset.Subsetter(options)
    cutter.populate(text=BODY_CHARACTERS)
    cutter.subset(font)
    font = instancer.instantiateVariableFont(font, {"wght": (400, 700)})
    font["head"].modified = font["head"].created
    font.recalcTimestamp = False
    font.flavor = "woff2"
    font.save(OUT / "national-park.woff2")


def main() -> None:
    source = Path(sys.argv[1])
    cut_body_font(Path(sys.argv[2]))
    for face, filename in FACES.items():
        font = TTFont(source / f"{filename}.ttf")
        flag_the_one(font)
        rename(font, face)
        options = subset.Options(
            layout_features=["kern"], name_IDs=["*"], notdef_outline=True, hinting=False
        )
        cutter = subset.Subsetter(options)
        cutter.populate(text=CHARACTERS)
        cutter.subset(font)
        font["head"].modified = font["head"].created  # Identical inputs give identical files.
        font.recalcTimestamp = False
        font.save(OUT / f"assay-engraved-{face}.ttf")
        font.flavor = "woff2"
        font.save(OUT / f"assay-engraved-{face}.woff2")


if __name__ == "__main__":
    main()
