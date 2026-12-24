"""ASSAY's own nameplates: the banner on the README and the card shown when a page is shared.

The core on them is no particular stock. It is what a perfect grade would look like, drawn by the
same rules as every other core, so it also serves as a key to the five rocks.
"""

from __future__ import annotations

from dataclasses import dataclass

from assay.config import LAYER_NAMES, Config
from assay.core_sample.core import RUN_CM, CoreSpec, Stratum, draw
from assay.core_sample.geometry import num
from assay.core_sample.lettering import Engraver, width
from assay.core_sample.plate import ENAMEL, ENAMEL_DEEP, GOLD, LABELS, PAINT, PAINT_DIM

HOOK = (
    "It drills through the US stock market every night, rejects almost everything, and stays quiet "
    "until it strikes something rare."
)


@dataclass(frozen=True, slots=True)
class Shape:
    """Where everything goes on one size of plate."""

    width: int
    height: int
    margin: float
    name: float  # Size of the wordmark.
    name_at: tuple[float, float]
    hook: float
    hook_at: tuple[float, float]
    hook_room: float
    core_at: float  # The core's centre line.
    radius: float
    letter: float  # Size of the labels. Zero leaves them off.
    corner: float = 22  # Link previews are cropped square, so a card fills its corners.


BANNER = Shape(1280, 430, 64, 104, (59, 149), 29, (520, 87), 700, 286, 50, 23)
NARROW = Shape(640, 600, 40, 126, (34, 154), 33, (40, 222), 560, 446, 46, 0)
CARD = Shape(1280, 640, 72, 156, (64, 196), 38, (72, 268), 1130, 484, 56, 26, 0)


def perfect_core(config: Config) -> CoreSpec:
    """Full marks in every layer. Nothing real has ever looked like this."""
    weights, veins = config.composite.weights, config.specimen.max_veins
    strata = tuple(Stratum(name, 100, weights[name], veins) for name in LAYER_NAMES)
    return CoreSpec(strata, (), "perfect")


def _wrap(text: str, size: float, room: float) -> list[str]:
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if width(longer, size) <= room:
            lines[-1] = longer
        else:
            lines.append(word)
    return lines


def nameplate(config: Config, shape: Shape) -> str:
    """Draw one nameplate as a standalone SVG."""
    s, ink = shape, Engraver("n")
    ink.write("ASSAY", *s.name_at, s.name, PAINT, face="wide")
    x, y = s.hook_at
    for i, line in enumerate(_wrap(HOOK, s.hook, s.hook_room)):
        ink.write(line, x, y + i * s.hook * 1.36, s.hook, PAINT)

    spec, bar = perfect_core(config), config.strike.min_grade
    cm = (s.width - 2 * s.margin) / RUN_CM
    core = draw(spec, radius=s.radius, cm=cm)
    end = s.margin + RUN_CM * cm
    foot = s.core_at + s.radius + 16
    ticks = "".join(
        f"M{num(s.margin + i * cm)} {num(foot)}v{16 if i % 10 == 0 else 10 if i % 5 == 0 else 5}"
        for i in range(101)
    )
    if s.letter:
        at = s.margin
        for stratum in reversed(spec.strata):  # Bedrock lies on the left, where the scale starts.
            ink.write(LABELS[stratum.layer], at + 4, s.core_at - s.radius - 16, s.letter, PAINT_DIM)
            at += stratum.thickness * cm
    at = s.margin + bar * cm
    size = s.letter or 24
    ink.write(f"strike bar {bar:g}", at - 14, foot + 19 + size, size, GOLD, anchor="end")
    screws = "".join(
        f'<circle cx="{x}" cy="{y}" r="6.5" fill="{ENAMEL_DEEP}"/>'
        f'<path d="M{x - 4} {y}h8" stroke="{PAINT_DIM}" stroke-width="1.5"/>'
        for x in (27, s.width - 27)
        for y in (27, s.height - 27)
    )
    title = f"ASSAY. {HOOK}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s.width} {s.height}" '
        f'width="{s.width}" height="{s.height}" role="img"><title>{title}</title>'
        f'<rect width="{s.width}" height="{s.height}" rx="{s.corner}" fill="{ENAMEL}"/>'
        f'<rect x="8" y="8" width="{s.width - 16}" height="{s.height - 16}" rx="16" fill="none" '
        f'stroke="{ENAMEL_DEEP}" stroke-width="2.4"/>{screws}'
        f'<g transform="matrix(0 1 -1 0 {num(end)} {num(s.core_at)})">{core.svg}</g>'
        f'<path d="M{num(s.margin)} {num(foot)}H{num(end)}{ticks}" stroke="{PAINT_DIM}" '
        'stroke-width="1.6" fill="none"/>'
        f'<path d="M{num(at)} {num(s.core_at - s.radius - 5)}V{num(foot + 19 + size)}" '
        f'stroke="{GOLD}" stroke-width="2.6" stroke-dasharray="9 6" fill="none"/>{ink.svg()}</svg>'
    )
