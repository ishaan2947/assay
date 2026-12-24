"""Shapes on the surface of a cylinder.

Textures are laid out flat, in surface units along and down the core, and then wrapped. That is why
grains near the edges look narrower: they are turning away from the viewer.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from assay.core_sample.prng import Stream

Point = tuple[float, float]


def num(value: float) -> str:
    """Coordinates to a tenth of a unit, which also hides last-digit differences between CPUs."""
    text = f"{value:.1f}"
    return "0" if text in ("-0.0", "0.0") else text.removesuffix(".0")


@dataclass(frozen=True, slots=True)
class Barrel:
    """The visible half of a core, ``radius`` wide, tipped slightly towards the viewer."""

    radius: float
    tilt: float

    @property
    def half_arc(self) -> float:
        return self.radius * math.pi / 2

    def wrap(self, s: float, z: float) -> Point:
        """Surface position (``s`` around, ``z`` down) to drawing position."""
        angle = max(-1.0, min(1.0, s / self.half_arc)) * math.pi / 2
        return self.radius * math.sin(angle), z + self.tilt * math.cos(angle)

    def ring(self, z: float, wobble: Sequence[float] = (), steps: int = 28) -> list[Point]:
        """A line around the core at depth ``z``, optionally uneven."""
        points = []
        for i in range(steps + 1):
            bump = wobble[i % len(wobble)] if wobble else 0.0
            points.append(self.wrap((2 * i / steps - 1) * self.half_arc, z + bump))
        return points


def polygon(points: Iterable[Point]) -> str:
    return "M" + "L".join(f"{num(x)} {num(y)}" for x, y in points) + "Z"


def polyline(points: Iterable[Point]) -> str:
    return "M" + "L".join(f"{num(x)} {num(y)}" for x, y in points)


def blob(points: Sequence[Point]) -> str:
    """A closed smooth curve that rounds off a polygon's corners, like a river pebble."""

    def middle(a: Point, b: Point) -> Point:
        return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2

    start = middle(points[-1], points[0])
    path = [f"M{num(start[0])} {num(start[1])}"]
    for i, corner in enumerate(points):
        end = middle(corner, points[(i + 1) % len(points)])
        path.append(f"Q{num(corner[0])} {num(corner[1])} {num(end[0])} {num(end[1])}")
    return "".join(path) + "Z"


def shrink(points: Sequence[Point], amount: float) -> list[Point]:
    """Pull a cell in towards its centre by roughly ``amount``, leaving a gap around it."""
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    out = []
    for x, y in points:
        distance = math.hypot(x - cx, y - cy)
        keep = max(0.25, 1 - amount / distance) if distance else 1.0
        out.append((cx + (x - cx) * keep, cy + (y - cy) * keep))
    return out


def _clip(cell: list[Point], site: Point, other: Point) -> list[Point]:
    """Keep the part of ``cell`` nearer to ``site`` than to ``other``."""
    mx, my = (site[0] + other[0]) / 2, (site[1] + other[1]) / 2
    nx, ny = other[0] - site[0], other[1] - site[1]
    out: list[Point] = []
    for i, a in enumerate(cell):
        b = cell[(i + 1) % len(cell)]
        da = (a[0] - mx) * nx + (a[1] - my) * ny
        db = (b[0] - mx) * nx + (b[1] - my) * ny
        if da <= 0:
            out.append(a)
        if (da < 0 < db) or (db < 0 < da):
            t = da / (da - db)
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def crystals(
    rng: Stream, left: float, right: float, top: float, bottom: float, size: float, jitter: float
) -> list[list[Point]]:
    """Interlocking cells (a Voronoi diagram of jittered points) covering a rectangle."""
    cols = max(1, round((right - left) / size)) + 2
    rows = max(1, round((bottom - top) / (size * 0.87))) + 2
    sites: dict[tuple[int, int], Point] = {}
    for r in range(rows):
        for c in range(cols):
            x = left + (c - 0.5 + (r % 2) / 2) * size + rng.between(-jitter, jitter) * size
            y = top + (r - 0.5) * size * 0.87 + rng.between(-jitter, jitter) * size
            sites[r, c] = (x, y)
    cells = []
    for (r, c), site in sites.items():
        reach = size * 2
        cell = [
            (site[0] - reach, site[1] - reach),
            (site[0] + reach, site[1] - reach),
            (site[0] + reach, site[1] + reach),
            (site[0] - reach, site[1] + reach),
        ]
        for dr in (-2, -1, 0, 1, 2):
            for dc in (-2, -1, 0, 1, 2):
                other = sites.get((r + dr, c + dc))
                if other is not None and (dr or dc):
                    cell = _clip(cell, site, other)
                    if len(cell) < 3:
                        break
            if len(cell) < 3:
                break
        if len(cell) >= 3:
            cells.append(cell)
    return cells
