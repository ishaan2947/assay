"""The website's smaller drawings: cores in their tray, the key to the rocks, the status plate."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from assay.config import LayerName
from assay.core_sample.core import INK, ROUNDNESS, RUN_CM, CoreSpec, draw
from assay.core_sample.geometry import Barrel, num, polygon
from assay.core_sample.lettering import Engraver, width
from assay.core_sample.lithology import ROCKS
from assay.core_sample.plate import ENAMEL, ENAMEL_DEEP, GOLD, PAINT, PAINT_DIM
from assay.core_sample.prng import Stream
from assay.phrasing import day_text
from assay.research.report import points
from assay.research.summary import Group, Stat

_RADIUS, _CM, _PAD = 36.0, 7.0, 10.0
_LENGTH = RUN_CM * _CM


def _svg(box: tuple[float, float, float, float], body: str, extra: str = "") -> str:
    _, _, w, h = box
    view = " ".join(num(v) for v in box)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" width="{num(w)}" '
        f'height="{num(h)}"{extra}>{body}</svg>'
    )


def lying_core(spec: CoreSpec, bar: float) -> str:
    """A core on its side in the tray.

    The foot of the hole is on the left, so the length recovered reads from zero like a bar chart.
    Every core shares one scale, and the strike bar crosses them all at the same place.
    """
    core = draw(spec, radius=_RADIUS, cm=_CM)
    reach = _RADIUS + _PAD
    return _svg(
        (-_PAD, -reach, _LENGTH + 2 * _PAD, 2 * reach),
        f'<g transform="matrix(0 1 -1 0 {num(_LENGTH)} 0)">{core.svg}</g>'
        f'<path d="M{num(bar * _CM)} {num(-reach)}V{num(reach)}" stroke="{GOLD}" '
        'stroke-width="2" stroke-dasharray="7 5" fill="none"/>',
        f' color="{PAINT}"',
    )


def ruler(bar: float, letter: float) -> str:
    """The tray's scale, which lines up with every ``lying_core`` below it."""
    ink = Engraver("r")
    foot = letter * 2.6 + 18
    ticks = []
    for cm in range(101):
        x = cm * _CM
        ticks.append(f"M{num(x)} {num(foot)}v{-15 if cm % 10 == 0 else -9 if cm % 5 == 0 else -5}")
        if cm % 20 == 0:
            anchor = "start" if cm == 0 else "end" if cm == 100 else "middle"
            edge = {0: -_PAD, 100: _PAD}.get(cm, 0)
            ink.write(str(cm), x + edge, foot - 21, letter, PAINT_DIM, anchor=anchor)  # type: ignore[arg-type]
    x = bar * _CM
    ink.write(f"strike bar {bar:g}", x, letter * 0.9, letter, GOLD, anchor="middle")
    body = (
        f'<path d="M0 {num(foot)}H{num(_LENGTH)}{"".join(ticks)}" stroke="{PAINT_DIM}" '
        f'stroke-width="1.4" fill="none"/><path d="M{num(x)} {num(foot)}l-7 -13h14z" '
        f'fill="{GOLD}"/>{ink.svg()}'
    )
    return _svg((-_PAD, 0, _LENGTH + 2 * _PAD, foot + 2), body)


def rock(layer: LayerName) -> str:
    """A long piece of one rock for the key. The page crops it to the height it needs."""
    barrel, height = Barrel(90, 13.5), 460.0
    uid = f"k{layer[0]}"
    kind = ROCKS[layer]
    texture = kind.texture(barrel, Stream(f"key/{layer}"), -20, height + 10, 82)
    foot = height - barrel.tilt - 2
    shape = polygon([(-90, 0), *barrel.ring(foot), (90, 0)])
    rim = "L".join(f"{num(x)} {num(y)}" for x, y in barrel.ring(foot))
    return _svg(
        (-92, 0, 184, height),
        f'<defs><clipPath id="{uid}"><path d="{shape}"/></clipPath>'
        f'<linearGradient id="{uid}s">{ROUNDNESS}</linearGradient></defs>'
        f'<g clip-path="url(#{uid})"><path fill="{kind.base}" d="{shape}"/>{texture}'
        f'<path fill="url(#{uid}s)" d="{shape}"/></g>'
        f'<path fill="none" stroke="{INK}" stroke-width="2" d="M-90 0V{num(foot)}M90 0V{num(foot)}'
        f'M{rim}"/>',
        ' preserveAspectRatio="xMidYMax slice"',
    )


def cap(layer: LayerName) -> str:
    """The cut face on top of the key's core."""
    rng = Stream("key/cap")
    places = [(math.sqrt(rng.unit()) * 0.92, rng.between(0, math.tau)) for _ in range(70)]
    specks = "".join(
        f"M{num(90 * r * math.cos(t))} {num(14.5 + 13.5 * r * math.sin(t))}h.1" for r, t in places
    )
    face = '<ellipse cy="14.5" rx="90" ry="13.5"'
    return _svg(
        (-92, 0, 184, 29),
        f'{face} fill="{ROCKS[layer].base}" stroke="{INK}" stroke-width="2"/>'
        f'{face} fill="#fff" fill-opacity=".22"/>'
        f'<path stroke="{INK}" stroke-opacity=".5" stroke-width="1.5" stroke-linecap="round" '
        f'd="{specks}"/>',
    )


@dataclass(frozen=True, slots=True)
class Hole:
    """The best grade of one session, and the specimen that earned it."""

    session: date
    grade: float
    ticker: str
    struck: bool
    page: str


def badge(live: bool, last: date | None) -> str:
    """The status plate shown on GitHub, which changes by itself when ASSAY goes live."""
    ink = Engraver("b")
    words, size = "Live" if live else "Shadow mode", 21.0
    lamp_x, text_x = 34.0, 52.0
    end = ink_end = text_x + width(words, size)
    note = f"last survey {day_text(last)}" if last else "no survey yet"
    ink.write(words, text_x, 27, size, PAINT)
    ink.write(note, ink_end + 16, 26.5, 17, PAINT_DIM)
    end += 16 + width(note, 17) + 30
    lamp = (
        f'<circle cx="{lamp_x}" cy="20" r="7" fill="#8fe3a5"/>'
        if live
        else f'<circle cx="{lamp_x}" cy="20" r="6" fill="none" stroke="{GOLD}" stroke-width="2.4"/>'
        f'<path d="M{lamp_x} 14a6 6 0 0 1 0 12z" fill="{GOLD}"/>'
    )
    title = f"ASSAY status: {words.lower()}, {note}"
    return _svg(
        (0, 0, round(end), 40),
        f"<title>{title}</title>"
        f'<rect width="{round(end)}" height="40" rx="9" fill="{ENAMEL}"/>'
        f'<rect x="3" y="3" width="{round(end) - 6}" height="34" rx="6.5" fill="none" '
        f'stroke="{ENAMEL_DEEP}" stroke-width="1.6"/>'
        f'<g fill="{ENAMEL_DEEP}"><circle cx="13" cy="20" r="3.4"/>'
        f'<circle cx="{round(end) - 13}" cy="20" r="3.4"/></g>{lamp}{ink.svg()}',
        ' role="img"',
    )


def depths(holes: Sequence[Hole], bar: float, size: tuple[int, int], letter: float) -> str:
    """How deep the best stock went, session by session. Every hole links to its specimen."""
    w, h = size
    top, left, right = 8.0, letter * 2.4, letter * 7
    edge = w - right
    scale = (h - top - 12) / 100
    pitch = (w - left - right) / max(len(holes), 24)
    thick = min(14.0, pitch * 0.62)
    parts = []
    for grade in (0, 25, 50, 100):
        y = top + grade * scale
        parts.append(f'<path class="grid" d="M{num(left)} {num(y)}H{num(edge)}"/>')
        parts.append(
            f'<text class="tick" x="{num(left - 10)}" y="{num(y + letter * 0.34)}" '
            f'text-anchor="end">{grade}</text>'
        )
    for i, hole in enumerate(holes):
        x = left + (i + 0.5) * pitch
        kind = "hole struck" if hole.struck else "hole"
        name = f"{hole.session.day} {hole.session:%b %Y}: {hole.ticker}, {hole.grade:.1f}"
        depth = max(1.0, hole.grade * scale)
        r = min(4.0, thick / 2, depth)
        a = x - thick / 2
        parts.append(
            f'<a href="{hole.page}" aria-label="{name}"><title>{name}</title>'
            f'<rect class="hit" x="{num(x - pitch / 2)}" y="{num(top)}" width="{num(pitch)}" '
            f'height="{num(100 * scale)}"/>'
            f'<path class="{kind}" d="M{num(a)} {num(top)}h{num(thick)}v{num(depth - r)}'
            f"a{num(r)} {num(r)} 0 0 1 {num(-r)} {num(r)}h{num(2 * r - thick)}"
            f'a{num(r)} {num(r)} 0 0 1 {num(-r)} {num(-r)}z"/></a>'
        )
    y = top + bar * scale
    parts.append(f'<path class="bar" d="M{num(left)} {num(y)}H{num(edge)}"/>')
    parts.append(
        f'<text class="bar-name" x="{num(edge + 8)}" y="{num(y + letter * 0.34)}">'
        f"strike bar {bar:g}</text>"
    )
    return f'<svg viewBox="0 0 {w} {h}" role="group">{"".join(parts)}</svg>'


def _reach(stat: Stat) -> tuple[float, float]:
    """The lowest and highest point an average's mark covers."""
    edge = stat.edge or 0.0
    return (
        edge if stat.low is None else min(edge, stat.low),
        edge if stat.high is None else max(edge, stat.high),
    )


def edges(groups: Sequence[Group], days: int, size: tuple[int, int], letter: float) -> str:
    """Each group's average against the market, with the range that luck leaves open."""
    w, h = size
    top, foot, left = letter * 1.4, letter * 1.9, letter * 3.1
    stats = [next(s for s in group.stats if s.days == days) for group in groups]
    known = [_reach(s) for s in stats if s.edge is not None]
    low = min([-0.01, *(r[0] for r in known)])
    high = max([0.01, *(r[1] for r in known)])
    step = next(s for s in (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0) if (high - low) / s <= 6)
    bottom_tick, top_tick = math.floor(low / step), math.ceil(high / step)
    scale = (h - top - foot) / ((top_tick - bottom_tick) * step)

    def at(share: float) -> float:
        return top + (top_tick * step - share) * scale

    parts = []
    for tick in range(bottom_tick, top_tick + 1):
        y = at(tick * step)
        kind = "bar" if tick == 0 else "grid"
        words = "SPY" if tick == 0 else points(tick * step).removesuffix(".0")
        parts.append(
            f'<path class="{kind}" d="M{num(left)} {num(y)}H{w}"/>'
            f'<text class="{"bar-name" if tick == 0 else "tick"}" x="{num(left - 9)}" '
            f'y="{num(y + letter * 0.34)}" text-anchor="end">{words}</text>'
        )
    pitch = (w - left) / len(groups)
    for i, (group, stat) in enumerate(zip(groups, stats, strict=True)):
        x = left + (i + 0.5) * pitch
        name = group.name.replace(" to ", "\u2013").replace(" and up", "+")
        parts.append(
            f'<text class="tick" x="{num(x)}" y="{num(h - letter * 0.4)}" '
            f'text-anchor="middle">{name}</text>'
        )
        if stat.edge is None:
            parts.append(
                f'<text class="tick" x="{num(x)}" y="{num(at(0) - letter * 0.5)}" '
                'text-anchor="middle">too few</text>'
            )
            continue
        reach_low, reach_high = _reach(stat)
        told = f"{group.name}: {points(stat.edge)} points against SPY, from {stat.count:,} finds"
        if stat.low is not None and stat.high is not None:
            told += f". Luck leaves {points(stat.low)} to {points(stat.high)} open"
        parts.append(
            f'<g class="edge"><title>{told}</title><rect class="hit" x="{num(x - pitch / 2)}" '
            f'y="{num(top)}" width="{num(pitch)}" height="{num(h - top - foot)}"/>'
            f'<path class="range" d="M{num(x)} {num(at(reach_high))}V{num(at(reach_low))}"/>'
            f'<circle cx="{num(x)}" cy="{num(at(stat.edge))}" r="6"/></g>'
        )
    return f'<svg viewBox="0 0 {w} {h}" role="group">{"".join(parts)}</svg>'
