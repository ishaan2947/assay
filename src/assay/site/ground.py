"""The picture on the front page: one survey, drawn as a slice through the ground.

It is a chart. Every grain is one listed company. Those turned away lie near the surface, in layers
named after the reason. Every company that was drilled sinks to the depth of its grade, so the
grains thin out on the way down and the strike bar usually has nothing beneath it.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from html import escape

from assay.core_sample.core import in_tenths
from assay.core_sample.geometry import num
from assay.core_sample.lettering import Engraver, width
from assay.core_sample.prng import Stream
from assay.phrasing import day_text
from assay.record import Finalist, Run

#: Why a company was not drilled, from the surface down, and the colour of its layer.
OVERBURDEN: tuple[tuple[str, str, str], ...] = (
    ("untraded", "not traded that day", "#57643f"),
    ("penny", "under $5 a share", "#6d7046"),
    ("illiquid", "too thinly traded", "#85794f"),
    ("unreported", "no quarterly US accounts", "#947f58"),
    ("financial", "finance and property", "#8a6f52"),
    ("unseasoned", "listed for under a year", "#775f4b"),
    ("small", "worth under $300 million", "#665349"),
    ("unreadable", "filings could not be fetched", "#584a45"),
)
#: The drilled zone darkens with depth, one flat field for every twenty grade points.
_DEEP = ("#4b565c", "#414c53", "#37424a", "#2d3840", "#232d35")
_PALE = ("#e9e4d0", "#cfc9b4", "#f7f4e6")
_GRAINS = ("#dfe5e3", "#aebbbd", "#f4f6ef")
PAINT, GOLD, RED = "#f1f2e8", "#f2c14e", "#ff9d87"


@dataclass(frozen=True, slots=True)
class Layout:
    """Sizes for one screen width. All three show the same companies."""

    name: str
    width: int
    left: int  # Room for lettering beside the grains. Zero puts it above them instead.
    pitch: float  # Space between grains.
    grain: float
    per_point: float  # Depth of one grade point.
    letter: float
    rig: float
    named: int  # How many finalists there is room to name.


LAYOUTS = (
    Layout("wide", 1440, 330, 7.7, 4.4, 3.9, 19, 1.05, 10),
    Layout("medium", 860, 300, 7.2, 4.1, 4.0, 18, 0.8, 5),
    Layout("narrow", 400, 0, 5.3, 3.1, 3.7, 16, 0.6, 3),
)


@dataclass(frozen=True, slots=True)
class Box:
    """A rectangle on the drawing, used to keep lettering clear of everything else."""

    x0: float
    y0: float
    x1: float
    y1: float

    def holds(self, x: float, y: float) -> bool:
        return self.x0 < x < self.x1 and self.y0 < y < self.y1

    def touches(self, other: Box) -> bool:
        across = self.x0 < other.x1 and other.x0 < self.x1
        return across and self.y0 < other.y1 and other.y0 < self.y1


@dataclass(frozen=True, slots=True)
class Label:
    words: str
    x: float
    foot: float
    size: float
    colour: str

    @property
    def box(self) -> Box:
        end = self.x + width(self.words, self.size)
        return Box(self.x, self.foot - self.size * 0.8, end, self.foot + 2)


@dataclass(frozen=True, slots=True)
class Stone:
    """A finalist in the ground, at the depth of its grade."""

    finalist: Finalist
    x: float
    y: float

    @property
    def colour(self) -> str:
        return GOLD if self.finalist.struck else PAINT

    @property
    def box(self) -> Box:
        return Box(self.x - 13, self.y - 13, self.x + 13, self.y + 13)


def _dots(points: Sequence[tuple[float, float]], colours: Sequence[str], size: float) -> str:
    """Thousands of round grains in a few compact paths, using short relative moves."""
    out = []
    for tone, colour in enumerate(colours):
        chosen = [(round(x), round(y)) for x, y in points[tone :: len(colours)]]
        if not chosen:
            continue
        chosen.sort(key=lambda p: (p[1] // 8, p[0]))
        steps, (px, py) = [f"M{chosen[0][0]} {chosen[0][1]}h0"], chosen[0]
        for x, y in chosen[1:]:
            steps.append(f"m{x - px} {y - py}h0")
            px, py = x, y
        out.append(
            f'<path d="{"".join(steps)}" fill="none" stroke="{colour}" stroke-width="{size}" '
            'stroke-linecap="round"/>'
        )
    return "".join(out)


class _Bed:
    """Lays grains down evenly but irregularly, the way sand settles.

    Each grain is offered a few places and takes the one furthest from those already lying there.
    That leaves no rows or streaks which might look like a pattern in the data.
    """

    _CELL, _OFFERS, _TRIES = 10.0, 6, 60

    def __init__(self, avoid: Sequence[Box] = ()) -> None:
        self._avoid = [Box(b.x0 - 3, b.y0 - 3, b.x1 + 3, b.y1 + 3) for b in avoid]
        self.grains: list[tuple[float, float]] = []
        self._cells: dict[tuple[int, int], list[tuple[float, float]]] = {}

    def _clearance(self, x: float, y: float) -> float:
        column, row = int(x / self._CELL), int(y / self._CELL)
        near = (
            (x - u) ** 2 + (y - v) ** 2
            for i in (column - 1, column, column + 1)
            for j in (row - 1, row, row + 1)
            for u, v in self._cells.get((i, j), ())
        )
        return min(near, default=self._CELL**2)

    def lay(self, rng: Stream, count: int, x0: float, x1: float, y0: float, y1: float) -> None:
        """Add exactly ``count`` grains inside a box."""
        for _ in range(count):
            offers: list[tuple[float, float]] = []
            for _ in range(self._TRIES):
                place = rng.between(x0, x1), rng.between(y0, y1)
                if not any(box.holds(*place) for box in self._avoid):
                    offers.append(place)
                    if len(offers) == self._OFFERS:
                        break
            grain = max(offers or [place], key=lambda place: self._clearance(*place))
            self.grains.append(grain)
            cell = int(grain[0] / self._CELL), int(grain[1] / self._CELL)
            self._cells.setdefault(cell, []).append(grain)


def _wavy(rng: Stream, y: float, w: float, swing: float) -> str:
    """The gently uneven contact between two layers, left to right."""
    a, b = rng.between(0, math.tau), rng.between(0, math.tau)
    points = [
        f"{num(x)} {num(y + swing * (math.sin(x / 170 + a) + 0.5 * math.sin(x / 61 + b)))}"
        for x in [i * w / 24 for i in range(25)]
    ]
    return "L".join(points)


def _rig(x: float, ground: float, scale: float) -> str:
    """A drill rig, in the same line weight as the lettering."""

    def at(dx: float, dy: float) -> str:
        return f"{num(x + dx * scale)} {num(ground - dy * scale)}"

    legs = f"M{at(-46, 0)}L{at(-9, 168)}M{at(46, 0)}L{at(9, 168)}"
    braces = "".join(
        f"M{at(-46 + 37 * a / 168, a)}L{at(46 - 37 * b / 168, b)}"
        f"M{at(46 - 37 * a / 168, a)}L{at(-46 + 37 * b / 168, b)}M{at(-46 + 37 * b / 168, b)}"
        f"L{at(46 - 37 * b / 168, b)}"
        for a, b in ((8, 48), (48, 86), (86, 120), (120, 148))
    )
    crown = f"M{at(-16, 168)}H{num(x + 16 * scale)}M{at(0, 168)}V{num(ground)}"
    shed = f"M{at(62, 0)}V{num(ground - 34 * scale)}L{at(92, 46)}L{at(122, 34)}V{num(ground)}"
    deck = f"M{at(-64, 5)}H{num(x + 134 * scale)}"
    return (
        f'<g class="rig" fill="none" stroke-width="{num(3 * scale + 0.4)}" stroke-linecap="round" '
        f'stroke-linejoin="round"><path d="{legs}{crown}{shed}{deck}"/>'
        f'<path stroke-width="{num(1.6 * scale + 0.3)}" d="{braces}"/></g>'
    )


def describe(run: Run) -> str:
    """The same information in words."""
    away = "; ".join(
        f"{run.turned_away[key]:,} {why}" for key, why, _ in OVERBURDEN if run.turned_away.get(key)
    )
    best = run.finalists[0] if run.finalists else None
    deepest = f" The deepest was {best.ticker}, at {in_tenths(best.grade)}." if best else ""
    return (
        f"A slice through the ground in which every grain is one listed company. Turned away near "
        f"the surface: {away or 'none'}. Below them, {run.counts['drilled']:,} drilled companies "
        f"sit at the depth of their grade.{deepest}"
    )


def picture(run: Run, bar: float, layout: Layout) -> str:
    """Draw ``run`` for one screen width, as a standalone SVG."""
    rng = Stream(f"ground-{run.session}")
    ink = Engraver(f"g{layout.name[0]}")
    w, left = layout.width, layout.left
    ground = 186 * layout.rig
    body: list[str] = []
    label_room = 0.0 if left else layout.letter + 12

    grain_left = float(left or 14)

    def depth_for(count: int) -> float:
        needed = max(8, count * layout.pitch**2 / (w - grain_left - 14))
        return max(layout.letter + 14, needed + label_room + 14)

    away = [
        (key, count, why, colour, depth_for(count))
        for key, why, colour in OVERBURDEN
        if (count := run.turned_away.get(key, 0))
    ]
    top = ground + sum(depth for *_, depth in away)
    ruler, field = (96.0, float(left)) if left else (54.0, 72.0)
    bar_y = top + bar * layout.per_point
    stones = lay_stones(run.finalists, layout, top, field)
    labels = label_stones(stones, layout, f"strike bar {bar:g}", bar_y, ruler)
    # Nothing may hide a grain. They can move sideways, because only their depth says anything.
    string = [drill_string(stones[0])] if stones else []

    y = ground
    surface = _wavy(rng.fork("surface"), y, w, 3)
    edge = surface
    for key, count, why, colour, depth in away:
        body.append(f'<path fill="{colour}" d="M{edge}V{num(y + depth + 12)}H0z"/>')
        inner = (y + 8 + label_room, y + depth - 6)  # Clear of the next layer's edge.
        bed = _Bed(string)
        bed.lay(rng.fork(key), count, grain_left, w - 14, *inner)
        body.append(_dots(bed.grains, _PALE, layout.grain))
        middle = y + (8 + layout.letter if not left else depth / 2 + layout.letter * 0.36)
        text = f"{count:,} {why}"
        ink.write(text, 24 if left else 14, middle, layout.letter, PAINT)
        y += depth
        edge = _wavy(rng.fork(f"edge-{key}"), y, w, 2.2)

    scale = layout.per_point
    zone = 100 * scale
    for i, colour in enumerate(_DEEP):
        start = top + i * zone / 5
        contact = edge if i == 0 else _wavy(rng.fork(f"deep{i}"), start, w, 1.6)
        body.append(f'<path fill="{colour}" d="M{contact}V{num(top + zone + 46)}H0z"/>')

    bed = _Bed([*string, *(s.box for s in stones), *(label.box for label in labels)])
    last = len(run.grades) - 1
    drawn = Counter(min(last, int(f.grade // 5)) for f in run.finalists)
    for band, count in enumerate(run.grades):
        depth, others = top + band * 5 * scale, count - drawn[band]
        bed.lay(rng.fork(f"band{band}"), others, field, w - 14, depth, depth + 5 * scale)
    body.append(_dots(bed.grains, _GRAINS, layout.grain))

    ticks = [f"M{num(ruler)} {num(top + 4)}V{num(top + zone)}"]
    for grade in range(0, 101, 5):
        at = top + grade * scale
        ticks.append(f"M{num(ruler)} {num(at)}h{-14 if grade % 20 == 0 else -7}")
        if grade % 20 == 0 and grade:
            ink.write(str(grade), ruler - 20, at + 6, layout.letter - 1, PAINT, anchor="end")
    body.append(f'<path d="{"".join(ticks)}" stroke="{PAINT}" stroke-width="1.5" fill="none"/>')
    if left:
        notes = (f"{run.counts['drilled']:,} drilled,", "each as deep", "as its grade")
        for i, text in enumerate(notes):
            ink.write(text, ruler + 20, top + 38 + i * (layout.letter + 8), layout.letter, PAINT)

    body.append(
        f'<path d="M{num(ruler)} {num(bar_y)}H{w}" stroke="{GOLD}" stroke-width="2.4" '
        'stroke-dasharray="11 7" fill="none"/>'
    )
    body.append(_draw_stones(stones, layout, ground))
    for label in labels:
        ink.write(label.words, label.x, label.foot, label.size, label.colour)
    height = round(top + zone + 40)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {height}" width="{w}" '
        f'height="{height}"><title>{escape(f"The survey of {day_text(run.session)}")}</title>'
        f"<desc>{escape(describe(run))}</desc>"
        "<style>.rig{stroke:#2c4338}@media(prefers-color-scheme:dark){.rig{stroke:#b9cbbb}}</style>"
        f"{''.join(body)}{ink.svg()}</svg>"
    )


def lay_stones(
    finalists: Sequence[Finalist], layout: Layout, top: float, field: float
) -> list[Stone]:
    """Spread the finalists out, best first. That one goes right of centre, under the rig."""
    room = layout.width - field - 60
    spots = [field + 40 + room * (i + 0.35) / len(finalists) for i in range(len(finalists))]
    spots.sort(key=lambda x: abs(x - layout.width * 0.66))
    return [
        Stone(finalist, x, top + finalist.grade * layout.per_point)
        for finalist, x in zip(finalists, spots, strict=True)
    ]


def drill_string(best: Stone) -> Box:
    return Box(best.x - 8, -math.inf, best.x + 8, best.y)


def _draw_stones(stones: Sequence[Stone], layout: Layout, ground: float) -> str:
    """The stones, with the drill string reaching the best of them."""
    if not stones:
        return _rig(layout.width * 0.72, ground, layout.rig)
    best, x, y = stones[0], num(stones[0].x), stones[0].y
    out = [
        f'<path d="M{x} {num(ground)}V{num(y - 12)}" stroke="#12181c" stroke-width="9"/>'
        f'<path d="M{x} {num(ground)}V{num(y - 12)}" stroke="#d8ddd2" stroke-width="4"/>'
        f'<path d="M{num(best.x - 9)} {num(y - 18)}h18l-9 14z" fill="{best.colour}"/>',
        _rig(best.x, ground, layout.rig),
    ]
    for stone in stones:
        x, y = num(stone.x), stone.y
        out.append(f'<circle cx="{x}" cy="{num(y)}" r="7" fill="{stone.colour}"/>')
        if not stone.finalist.struck:
            out.append(
                f'<path d="M{num(stone.x - 4)} {num(y - 4)}l8 8m0 -8l-8 8" stroke="#a5301c" '
                'stroke-width="2.6" stroke-linecap="round"/>'
            )
    return "".join(out)


def _beside(stone: Stone, wide: float, size: float) -> Iterator[tuple[float, float]]:
    """Places for a stone's name, from the most natural to the last resort."""
    level = stone.y + size * 0.36
    for shift in (0, 5, -5, 10, -10):
        yield stone.x + 14, level + shift
        yield stone.x - 14 - wide, level + shift
    yield stone.x - wide / 2, stone.y + 15 + size * 0.8
    yield stone.x - wide / 2, stone.y - 16


def label_stones(
    stones: Sequence[Stone], layout: Layout, bar: str, bar_y: float, ruler: float
) -> list[Label]:
    """Name the strike bar and as many stones as there is clear space for.

    A name with nowhere to go is left out. Every finalist is listed below the picture anyway.
    """
    taken = [stone.box for stone in stones]
    if stones:
        taken.append(drill_string(stones[0]))

    def first_free(
        words: str, size: float, colour: str, places: Iterator[tuple[float, float]]
    ) -> Label | None:
        for x, foot in places:
            label = Label(words, x, foot, size, colour)
            inside = ruler + 4 <= label.box.x0 and label.box.x1 <= layout.width - 8
            if inside and not any(label.box.touches(other) for other in taken):
                taken.append(label.box)
                return label
        return None

    near = ruler + (20 if layout.left else 12)
    along = [
        (x, foot)
        for away in (0, 12, 24)  # Close to the line if it can be, just under or just over it.
        for foot in (bar_y + layout.letter + 9 + away, bar_y - 9 - away)
        for x in (near + 12 * i for i in range(layout.width // 12))
    ]
    name = first_free(bar, layout.letter, GOLD, iter(along))
    labels = [name or Label(bar, *along[0], layout.letter, GOLD)]
    taken.append(Box(ruler, bar_y - 3, layout.width, bar_y + 3))
    size = layout.letter - 1
    for stone in stones[: layout.named]:
        ticker = stone.finalist.ticker
        places = _beside(stone, width(ticker, size), size)
        found = first_free(ticker, size, stone.colour, places)
        if found:
            labels.append(found)
    return labels
