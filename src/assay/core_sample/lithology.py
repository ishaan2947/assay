"""The five rocks. Each takes a depth range and a score, and returns SVG for its texture.

========== ============== ===================================================================
Layer      Rock           What the score changes
========== ============== ===================================================================
momentum   greensand      steeper, denser current bedding
conviction conglomerate   more and larger pebbles: separate people arriving at the same place
dislocation breccia       wider gaps and more rotation between broken blocks
value      limestone      tighter bedding and more fossils
quality    granite        finer, tighter crystals
========== ============== ===================================================================
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from assay.config import LayerName
from assay.core_sample.geometry import (
    Barrel,
    Point,
    blob,
    crystals,
    num,
    polygon,
    polyline,
    shrink,
)
from assay.core_sample.prng import Stream


@dataclass(frozen=True, slots=True)
class Rock:
    name: str
    base: str
    texture: Callable[[Barrel, Stream, float, float, float], str]


def _fill(shapes: dict[str, list[str]], extra: str = "") -> str:
    return "".join(f'<path fill="{c}"{extra} d="{"".join(d)}"/>' for c, d in shapes.items() if d)


def _stroke(paths: list[str], colour: str, width: float, opacity: float = 1.0) -> str:
    if not paths:
        return ""
    faded = f' stroke-opacity="{opacity:g}"' if opacity < 1 else ""
    return (
        f'<path fill="none" stroke="{colour}" stroke-width="{width:g}"{faded} '
        f'stroke-linecap="round" stroke-linejoin="round" d="{"".join(paths)}"/>'
    )


def _wrap(barrel: Barrel, cell: list[Point]) -> list[Point]:
    return [barrel.wrap(s, z) for s, z in cell]


def granite(barrel: Barrel, rng: Stream, top: float, bottom: float, score: float) -> str:
    size = 17 - 7 * score / 100
    arc = barrel.half_arc
    shapes: dict[str, list[str]] = defaultdict(list)
    tones = ["#dcd3ce"] * 7 + ["#c89c93"] * 5 + ["#a7a3a6"] * 4 + ["#8a8589"] * 2 + ["#2b292d"] * 3
    for cell in crystals(rng, -arc, arc, top - 20, bottom, size, 0.36):
        shapes[rng.pick(tones)].append(polygon(_wrap(barrel, shrink(cell, 0.55))))
    glints = []
    for _ in range(int(score / 4)):
        x, y = barrel.wrap(rng.between(-arc, arc) * 0.9, rng.between(top - 8, bottom))
        glints.append(f"M{num(x - 1.6)} {num(y)}h3.2M{num(x)} {num(y - 1.6)}v3.2")
    return _fill(shapes) + _stroke(glints, "#fffaf5", 0.7, 0.8)


def limestone(barrel: Barrel, rng: Stream, top: float, bottom: float, score: float) -> str:
    arc = barrel.half_arc
    course = 17 - 6 * score / 100
    z = top - barrel.tilt
    beds, joints, pale = [], [], []
    row = 0
    while z < bottom + course:
        phase = rng.between(0, math.tau)
        wave = [math.sin(phase + i * 0.45) * 0.9 + rng.between(-0.35, 0.35) for i in range(29)]
        beds.append(polyline(barrel.ring(z, wave)))
        s = -arc + (row % 2) * 17 + rng.between(-4, 4)
        while s < arc:
            lean = rng.between(-1.2, 1.2)
            joints.append(polyline([barrel.wrap(s, z + 0.6), barrel.wrap(s + lean, z + course)]))
            if rng.chance(0.3):
                width = rng.between(20, 32)
                corners = [(s, z), (s + width, z), (s + width, z + course), (s, z + course)]
                pale.append(polygon(_wrap(barrel, shrink(corners, 1.4))))
            s += rng.between(27, 39)
        z += course * rng.between(0.9, 1.1)
        row += 1
    fossils = []
    for _ in range(int((score / 100) ** 2 * (bottom - top) / 9)):
        x, y = barrel.wrap(rng.between(-arc, arc) * 0.82, rng.between(top, bottom - 6))
        fossils.append(_shell(rng, x, y) if rng.chance(0.55) else _crinoid(rng, x, y))
    return (
        _fill({"#dfe2dc": pale})
        + _stroke(beds, "#6f7a78", 0.9)
        + _stroke(joints, "#7f8a88", 0.7)
        + _stroke(fossils, "#48524f", 0.8)
    )


def _shell(rng: Stream, x: float, y: float) -> str:
    """A small ribbed bivalve."""
    size, turn = rng.between(4.5, 7), rng.between(0, math.tau)
    ribs = []
    rim = []
    for i in range(7):
        angle = turn + (i - 3) * 0.3
        reach = size * (1 - abs(i - 3) * 0.05)
        tip = (x + reach * math.cos(angle), y + reach * math.sin(angle) * 0.9)
        rim.append(tip)
        ribs.append(polyline([(x, y), tip]))
    return "".join(ribs) + polyline(rim)


def _crinoid(rng: Stream, x: float, y: float) -> str:
    """A sea-lily stem seen end on: two rings and a dot."""
    r = rng.between(2.4, 4)
    return "".join(
        f"M{num(x - k)} {num(y)}a{num(k)} {num(k * 0.88)} 0 1 0 {num(2 * k)} 0"
        f"a{num(k)} {num(k * 0.88)} 0 1 0 {num(-2 * k)} 0"
        for k in (r, r * 0.45)
    )


def breccia(barrel: Barrel, rng: Stream, top: float, bottom: float, score: float) -> str:
    arc = barrel.half_arc
    size = 24 + 12 * score / 100
    gap = 1.2 + 2.6 * score / 100
    shapes: dict[str, list[str]] = defaultdict(list)
    bedding, edges = [], []
    tones = ["#8b93ab", "#747d98", "#a3aabd", "#666e88", "#959db3"]
    for cell in crystals(rng, -arc, arc, top - 24, bottom, size, 0.42):
        block = shrink(cell, gap)
        shapes[rng.pick(tones)].append(polygon(_wrap(barrel, block)))
        edges.append(polygon(_wrap(barrel, block)))
        # Each block keeps the bedding it had before it broke, now pointing its own way.
        turn = rng.between(-1, 1) * (0.2 + 1.3 * score / 100)
        cx = sum(p[0] for p in block) / len(block)
        cy = sum(p[1] for p in block) / len(block)
        reach = min(math.hypot(px - cx, py - cy) for px, py in block) * 0.86
        for k in (-0.62, -0.2, 0.22, 0.64):
            half = reach * math.sqrt(1 - k * k)
            ox, oy = cx - math.sin(turn) * k * reach, cy + math.cos(turn) * k * reach
            a = barrel.wrap(ox - math.cos(turn) * half, oy - math.sin(turn) * half)
            b = barrel.wrap(ox + math.cos(turn) * half, oy + math.sin(turn) * half)
            bedding.append(polyline([a, b]))
    return (
        _fill(shapes)
        + _stroke(bedding, "#30364a", 0.75, 0.75)
        + _stroke(edges, "#d5d9e4", 0.5, 0.55)
    )


def conglomerate(barrel: Barrel, rng: Stream, top: float, bottom: float, score: float) -> str:
    arc = barrel.half_arc
    size = 13 + 11 * score / 100
    present = 0.35 + 0.6 * score / 100
    shapes: dict[str, list[str]] = defaultdict(list)
    shine, grit = [], []
    tones = ["#d9c4ae", "#c28d6b", "#a9583c", "#e6d8c6", "#8f7a6c", "#b87a58"]
    for _ in range(int((bottom - top) * 2.2)):
        x, y = barrel.wrap(rng.between(-arc, arc), rng.between(top - 16, bottom))
        grit.append(f"M{num(x)} {num(y)}h.1")
    for cell in crystals(rng, -arc, arc, top - 18, bottom, size, 0.3):
        if not rng.chance(present):
            continue
        pebble = shrink(cell, rng.between(0.6, 1.8))
        shapes[rng.pick(tones)].append(blob(_wrap(barrel, pebble)))
        cx = sum(p[0] for p in pebble) / len(pebble)
        cy = sum(p[1] for p in pebble) / len(pebble)
        arcs = [
            barrel.wrap(cx + size * 0.24 * math.cos(t), cy + size * 0.22 * math.sin(t))
            for t in (3.3, 3.8, 4.3, 4.8)
        ]
        shine.append(polyline(arcs))
    return (
        _stroke(grit, "#5b2417", 1.5, 0.8)
        + _fill(shapes, ' stroke="#4a1f14" stroke-width=".7"')
        + _stroke(shine, "#fff6ea", 0.9, 0.7)
    )


def greensand(barrel: Barrel, rng: Stream, top: float, bottom: float, score: float) -> str:
    arc = barrel.half_arc
    slope = 0.12 + 0.5 * score / 100
    spacing = 6.5 - 2.6 * score / 100
    laminae, surfaces, grains = [], [], []
    z = bottom + 2
    direction = 1
    while z > top - barrel.tilt - 4:
        height = rng.between(20, 32)
        phase = rng.between(0, math.tau)
        wave = [math.sin(phase + i * 0.3) * 2.2 for i in range(29)]
        surfaces.append(polyline(barrel.ring(z, wave)))
        s = -arc - height / slope
        while s < arc + height / slope:
            points = []
            for k in range(6):
                t = k / 5
                # Laminae flatten as they reach the surface they were laid on.
                along = s + direction * (height / slope) * (t**0.6) * 0.62
                if -arc <= along <= arc:
                    points.append(barrel.wrap(along, z - height * t))
            if len(points) > 1:
                laminae.append(polyline(points))
            s += spacing * rng.between(1.5, 2.3)
        z -= height
        direction = -direction if rng.chance(0.35) else direction
    for _ in range(int((bottom - top) * (0.8 + score / 45))):
        x, y = barrel.wrap(rng.between(-arc, arc), rng.between(top - 16, bottom))
        grains.append(f"M{num(x)} {num(y)}h.1")
    return (
        _stroke(laminae, "#56663c", 0.85)
        + _stroke(surfaces, "#3c4a2a", 1.3)
        + _stroke(grains, "#2f3b20", 1.3, 0.7)
    )


ROCKS: dict[LayerName, Rock] = {
    "momentum": Rock("greensand", "#94a56c", greensand),
    "conviction": Rock("conglomerate", "#8a432d", conglomerate),
    "dislocation": Rock("breccia", "#343a4d", breccia),
    "value": Rock("limestone", "#c6cbc5", limestone),
    "quality": Rock("granite", "#57525a", granite),
}
