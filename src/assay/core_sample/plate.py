"""The specimen plate: a core beside its scale and labels, as one self-contained picture.

Used where nothing else can be relied on: email, the README and link previews. It carries its own
background so it looks the same on a light page and a dark one, and its lettering is drawn as
shapes so it needs no fonts.
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape

import resvg_py

from assay.config import LayerName
from assay.core_sample.core import RUN_CM, CoreSpec, draw, in_tenths
from assay.core_sample.geometry import num
from assay.core_sample.lettering import Engraver, shorten, width
from assay.core_sample.lithology import ROCKS

ENAMEL = "#3d5a4c"  # The green of an old survey theodolite.
ENAMEL_DEEP = "#2c4338"
PAINT = "#eef1e6"  # Engraving filled with off-white paint.
PAINT_DIM = "#bccabd"
GOLD = "#f2c14e"
RED = "#ffa08a"

LABELS: dict[LayerName, str] = {
    "momentum": "Momentum",
    "conviction": "Conviction",
    "dislocation": "Dislocation",
    "value": "Value",
    "quality": "Quality",
}

WIDTH = 640
_CORE_X, _TOP, _CM, _RULER = 236.0, 96.0, 5.6, 96.0
_LABEL_X = 374.0
_FOOT = _TOP + RUN_CM * _CM


def _spread(wanted: list[float], gap: float, low: float, high: float) -> list[float]:
    """Nudge label positions apart so none overlap, moving each as little as needed."""
    order = sorted(range(len(wanted)), key=wanted.__getitem__)
    out = list(wanted)
    floor = low
    for i in order:
        out[i] = max(out[i], floor)
        floor = out[i] + gap
    ceiling = high
    for i in reversed(order):
        out[i] = min(out[i], ceiling)
        ceiling = out[i] - gap
    return out


def describe(spec: CoreSpec, title: str) -> str:
    """The picture in words, for screen readers and blocked images."""
    layers = ", ".join(f"{LABELS[s.layer]} {s.score:.0f}" for s in reversed(spec.strata))
    reasons = "; ".join(f.label for f in spec.fractures)
    broken = f" Broken by: {reasons}." if reasons else " No fractures."
    return f"{title}. {in_tenths(spec.recovered)} of 100 cm recovered. {layers}.{broken}"


def _scale(ink: Engraver, bar: float) -> str:
    """The ruler, numbered from the bottom of the hole, with a set-point at the strike bar."""
    lines = [f"M{num(_RULER)} {num(_TOP)}V{num(_FOOT)}"]
    for cm in range(101):
        y = _FOOT - cm * _CM
        length = 16 if cm % 10 == 0 else 10 if cm % 5 == 0 else 5
        lines.append(f"M{num(_RULER - length)} {num(y)}H{num(_RULER)}")
        if cm % 20 == 0 and abs(cm - bar) > 4:
            ink.write(str(cm), _RULER - 24, y + 7, 21, PAINT_DIM, anchor="end")
    y = _FOOT - bar * _CM
    ink.write(f"{bar:g}", _RULER - 24, y + 7, 21, GOLD, anchor="end")
    return (
        f'<path stroke="{PAINT_DIM}" stroke-width="1.4" fill="none" d="{"".join(lines)}"/>'
        f'<path fill="{GOLD}" d="M{num(_RULER + 17)} {num(y)}l-15 -7v14z"/>'
        f'<path stroke="{GOLD}" stroke-width="1.8" stroke-dasharray="6 5" fill="none" '
        f'd="M{num(_RULER + 22)} {num(y)}H{num(_CORE_X - 88)}"/>'
    )


def plate(
    spec: CoreSpec, *, title: str, strong_at: Callable[[LayerName], float], bar: float
) -> str:
    """Render the plate as a standalone SVG document."""
    height = round(_FOOT + 46 + 30 * len(spec.fractures) + (12 if spec.fractures else 0))
    core = draw(spec, radius=84, cm=_CM)
    ink = Engraver(f"g{spec.seed[:6]}")
    scale = _scale(ink, bar)

    reached = spec.recovered >= bar
    grade = in_tenths(spec.recovered)
    ink.write(grade, WIDTH - 32, 64, 50, GOLD if reached else PAINT, face="wide", anchor="end")
    ink.write("cm of core recovered", _CORE_X - 84, 42, 21, PAINT)
    ink.write(f"strike bar {bar:g} of 100", _CORE_X - 84, 66, 18, GOLD)

    wanted = [_TOP + sum(core.spans[s.layer]) / 2 + 12 for s in spec.strata]
    places = _spread(wanted, 52, _TOP + 34, _FOOT)
    leaders = []
    for stratum, want, y in zip(spec.strata, wanted, places, strict=True):
        rock = ROCKS[stratum.layer].name
        if not stratum.score:
            note = f"{rock}, none found"
        elif stratum.score >= strong_at(stratum.layer):
            note = f"{rock}, strong"
        else:
            note = rock
        ink.write(LABELS[stratum.layer], _LABEL_X, y + 1, 25, PAINT)
        ink.write(note, _LABEL_X, y + 22, 17, PAINT_DIM)
        ink.write(f"{stratum.score:.0f}", WIDTH - 32, y + 2, 31, PAINT, face="wide", anchor="end")
        leaders.append(
            f"M{num(_CORE_X + 91)} {num(want - 6)}L{num(_LABEL_X - 27)} {num(y - 6)}"
            f"H{num(_LABEL_X - 9)}"
        )

    crosses = []
    for i, fracture in enumerate(spec.fractures):
        y = _FOOT + 56 + 30 * i
        room = WIDTH - 112
        size = next((z for z in (21, 19, 17) if width(fracture.label, z) <= room), 17)
        ink.write(shorten(fracture.label, size, room), 74, y, size, RED)
        crosses.append(f"M{44} {num(y - 14)}l14 14m0 -14l-14 14")
    for depth in core.fracture_depths:
        y = _TOP + depth + 12
        crosses.append(f"M{num(_CORE_X - 116)} {num(y - 7)}l12 12m0 -12l-12 12")

    screws = "".join(
        f'<circle cx="{x}" cy="{y}" r="5.5" fill="{ENAMEL_DEEP}"/>'
        f'<path d="M{x - 3.4} {y}h6.8" stroke="{PAINT_DIM}" stroke-width="1.3"/>'
        for x in (23, WIDTH - 23)
        for y in (23, height - 23)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" '
        f'width="{WIDTH}" height="{height}" role="img" color="{PAINT}">'
        f"<title>{escape(title)}</title><desc>{escape(describe(spec, title))}</desc>"
        f'<rect width="{WIDTH}" height="{height}" rx="18" fill="{ENAMEL}"/>'
        f'<rect x="7" y="7" width="{WIDTH - 14}" height="{height - 14}" rx="13" fill="none" '
        f'stroke="{ENAMEL_DEEP}" stroke-width="2"/>{screws}{scale}'
        f'<path stroke="{PAINT_DIM}" stroke-width="1.2" fill="none" d="{"".join(leaders)}"/>'
        f'<g transform="translate({num(_CORE_X)} {num(_TOP)})">{core.svg}</g>'
        f'<path stroke="{RED}" stroke-width="2.4" stroke-linecap="round" fill="none" '
        f'd="{"".join(crosses)}"/>{ink.svg()}</svg>'
    )


def to_png(svg: str, width: int) -> bytes:
    """Rasterise without touching system fonts, so every machine gives the same picture."""
    return bytes(resvg_py.svg_to_bytes(svg_string=svg, width=width, skip_system_fonts=True))
