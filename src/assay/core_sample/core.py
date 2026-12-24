"""The core sample: a stock's evidence drawn as a drill core.

The drawing is an exact chart. The drill makes a 100 cm run, and each stratum's thickness is the
points that layer earned, so the length of core recovered *is* the grade. Veins appear only in
layers with exceptional evidence, and every veto breaks the core.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass

from assay.config import LayerName
from assay.core_sample.geometry import Barrel, Point, num, polygon, polyline
from assay.core_sample.lithology import ROCKS
from assay.core_sample.prng import Stream

INK = "#17160f"
RUN_CM = 100.0
#: Light falls on the core from the upper left, whatever the rock.
ROUNDNESS = (
    '<stop stop-color="#0b0a08" stop-opacity=".66"/>'
    '<stop offset=".1" stop-color="#0b0a08" stop-opacity=".34"/>'
    '<stop offset=".27" stop-color="#fff" stop-opacity=".2"/>'
    '<stop offset=".36" stop-color="#fff" stop-opacity=".05"/>'
    '<stop offset=".62" stop-color="#0b0a08" stop-opacity=".1"/>'
    '<stop offset=".86" stop-color="#0b0a08" stop-opacity=".42"/>'
    '<stop offset="1" stop-color="#0b0a08" stop-opacity=".72"/>'
)


def in_tenths(centimetres: float) -> str:
    """A grade or length to one decimal, rounded down so it never looks better than it is."""
    return f"{math.floor(centimetres * 10 + 1e-6) / 10:.1f}"


@dataclass(frozen=True, slots=True)
class Stratum:
    layer: LayerName
    score: float
    weight: float
    veins: int = 0

    @property
    def thickness(self) -> float:
        """Centimetres of core, which are also points of the final grade."""
        return self.score * self.weight / 100


@dataclass(frozen=True, slots=True)
class Fracture:
    label: str
    layer: LayerName


@dataclass(frozen=True, slots=True)
class CoreSpec:
    """Everything the drawing depends on. Equal specs always give byte-identical drawings."""

    strata: tuple[Stratum, ...]  # Surface first, bedrock last.
    fractures: tuple[Fracture, ...]
    evidence: str  # Canonical text of the measurements, which seeds the texture.

    @property
    def recovered(self) -> float:
        return sum(s.thickness for s in self.strata)

    @property
    def seed(self) -> str:
        strata = ";".join(f"{s.layer}={s.score:.1f}*{s.weight:g}+{s.veins}" for s in self.strata)
        cracks = ";".join(f"{f.layer}:{f.label}" for f in self.fractures)
        return hashlib.sha256(f"{strata}|{cracks}|{self.evidence}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Drawing:
    """SVG for a core, in units where y=0 is the top of the run, plus where things ended up."""

    svg: str
    spans: dict[LayerName, tuple[float, float]]
    fracture_depths: tuple[float, ...]


def _silhouette(barrel: Barrel, top: float, bottom: float) -> str:
    under = barrel.ring(bottom)
    return polygon([(-barrel.radius, top), *under, (barrel.radius, top)])


def _vein(barrel: Barrel, rng: Stream, top: float, bottom: float, dip: float) -> str:
    """One ragged seam of gold with a couple of offshoots, tilted by ``dip`` (-1 to 1)."""
    arc, height = barrel.half_arc, bottom - top
    middle = rng.between(0.42, 0.58)
    lean = 0.27 * dip * rng.between(0.75, 1.1)
    start, end = middle - lean, middle + lean
    steps = 15
    spine: list[Point] = []
    drift = 0.0
    for i in range(steps + 1):
        t = i / steps
        drift += rng.between(-0.045, 0.045)
        depth = min(0.96, max(0.04, start + (end - start) * t + drift))
        spine.append(((2 * t - 1) * arc, top + height * depth))
    girth = min(4.6, 1.6 + height * 0.028)
    seams = [(spine, girth)]
    for _ in range(2 if height > 30 else 1):
        s, z = spine[3 + int(rng.unit() * (steps - 6))]
        way = 1 if rng.chance(0.5) else -1
        branch = [(s, z)]
        for _ in range(5):
            s += way * rng.between(6, 13)
            z += rng.pick((-1, 1)) * rng.between(0.02, 0.09) * height
            branch.append((s, min(bottom - 1, max(top + 1, z))))
        seams.append((branch, girth * 0.5))

    def ribbon(points: Sequence[Point], half: float, lift: float) -> str:
        upper, lower = [], []
        for i, (s, z) in enumerate(points):
            taper = math.sin(math.pi * (0.12 + 0.76 * i / (len(points) - 1)))
            swell = half * taper * (0.75 + 0.5 * math.sin(i * 1.9))
            upper.append(barrel.wrap(s, z - swell - lift))
            lower.append(barrel.wrap(s, z + swell - lift))
        return polygon([*upper, *reversed(lower)])

    dark = "".join(ribbon(p, w + 1.1, -0.5) for p, w in seams)
    gold = "".join(ribbon(p, w, 0) for p, w in seams)
    shine = "".join(ribbon(p, w * 0.34, w * 0.3) for p, w in seams)
    return (
        f'<path fill="#4f340a" d="{dark}"/><path fill="#dba11f" d="{gold}"/>'
        f'<path fill="#ffe9a6" d="{shine}"/>'
    )


def _crack(barrel: Barrel, rng: Stream, depth: float) -> list[Point]:
    tilt = rng.between(-9, 9)
    points = []
    for i in range(13):
        t = i / 12
        # Teeth shrink towards the rim, where the break is seen edge-on.
        jag = rng.between(-8, 8) * math.sin(math.pi * t) if 0 < i < 12 else 0
        points.append(barrel.wrap((2 * t - 1) * barrel.half_arc, depth + tilt * (t - 0.5) + jag))
    points[0] = (-barrel.radius - 6, points[0][1])
    points[-1] = (barrel.radius + 6, points[-1][1])
    return points


def _fracture_depths(spec: CoreSpec, spans: dict[LayerName, tuple[float, float]]) -> list[float]:
    """Put each break inside the layer it discredits, keeping neighbouring breaks apart."""
    rng = Stream(spec.seed).fork("fracture-depths")
    depths: list[float] = []
    for fracture in spec.fractures:
        top, bottom = spans[fracture.layer]
        depths.append(top + (bottom - top) * rng.between(0.3, 0.7))
    top_of_core = min(t for t, _ in spans.values())
    end_of_core = max(b for _, b in spans.values())
    if not depths or end_of_core - top_of_core < 1:
        return []
    spacing = min(26.0, (end_of_core - top_of_core) / (len(depths) + 1))
    order = sorted(range(len(depths)), key=depths.__getitem__)
    floor = top_of_core + max(spacing * 0.6, min(24.0, (end_of_core - top_of_core) * 0.4))
    for rank, i in enumerate(order):
        remaining = len(order) - rank - 1
        ceiling = end_of_core - spacing * (remaining + 0.6)
        depths[i] = min(max(depths[i], floor), ceiling)
        floor = depths[i] + spacing
    return depths


def draw(spec: CoreSpec, *, radius: float = 90.0, cm: float = 5.4) -> Drawing:
    """Draw the core centred on x=0, with ``cm`` drawing units to the centimetre."""
    barrel = Barrel(radius, radius * 0.15)
    rng = Stream(spec.seed)
    uid = f"c{spec.seed[:8]}"
    end = RUN_CM * cm
    top = end - spec.recovered * cm

    spans: dict[LayerName, tuple[float, float]] = {}
    z = top
    for stratum in spec.strata:
        spans[stratum.layer] = (z, z + stratum.thickness * cm)
        z += stratum.thickness * cm

    defs, body, contacts = [], [], []
    for stratum in spec.strata:
        a, b = spans[stratum.layer]
        if b - a < 0.05:
            continue
        rock = ROCKS[stratum.layer]
        stream = rng.fork(stratum.layer)
        wobble = [stream.between(-1.5, 1.5) for _ in range(29)] if a > top else []
        upper = barrel.ring(a, wobble)
        clip = polygon([*upper, *reversed(barrel.ring(b + 3))])
        defs.append(f'<clipPath id="{uid}{stratum.layer}"><path d="{clip}"/></clipPath>')
        texture = rock.texture(barrel, stream, a, b + 3, stratum.score)
        # Veins in one rock open along the same stress, so they run side by side, never crossed.
        dip = stream.fork("dip").pick((-1.0, 1.0))
        band = (b - a) / max(1, stratum.veins)
        veins = "".join(
            _vein(barrel, stream.fork(f"vein{i}"), a + i * band, a + (i + 1) * band, dip)
            for i in range(stratum.veins)
        )
        body.append(
            f'<g clip-path="url(#{uid}{stratum.layer})">'
            f'<path fill="{rock.base}" d="{clip}"/>{texture}{veins}</g>'
        )
        if a > top:
            contacts.append(polyline(upper))

    if not body:
        return Drawing(_empty_run(barrel, top), spans, ())

    shape = _silhouette(barrel, top, end)
    cap = next(s for s in spec.strata if s.thickness * cm >= 0.05)
    speck = rng.fork("cap")
    specks = "".join(
        f"M{num(radius * r * math.cos(t))} {num(top + barrel.tilt * r * math.sin(t))}h.1"
        for r, t in (
            (math.sqrt(speck.unit()) * 0.92, speck.between(0, math.tau)) for _ in range(70)
        )
    )
    defs.append(
        f'<linearGradient id="{uid}s">{ROUNDNESS}</linearGradient>'
        f'<clipPath id="{uid}o"><path d="{shape}"/></clipPath>'
    )
    whole = (
        f'<g clip-path="url(#{uid}o)">{"".join(body)}'
        f'<path fill="none" stroke="{INK}" stroke-width="1.5" d="{"".join(contacts)}"/>'
        f'<path fill="url(#{uid}s)" d="{shape}"/></g>'
        f'<path fill="none" stroke="{INK}" stroke-width="1.6" stroke-linejoin="round" d="{shape}"/>'
        f'<ellipse cy="{num(top)}" rx="{num(radius)}" ry="{num(barrel.tilt)}" '
        f'fill="{ROCKS[cap.layer].base}" stroke="{INK}" stroke-width="1.6"/>'
        f'<ellipse cy="{num(top)}" rx="{num(radius)}" ry="{num(barrel.tilt)}" '
        'fill="#fff" fill-opacity=".22"/>'
        f'<path stroke="{INK}" stroke-opacity=".5" stroke-width="1.5" stroke-linecap="round" '
        f'd="{specks}"/>'
    )

    depths = _fracture_depths(spec, spans)
    if depths:
        whole, more = _broken(barrel, rng, whole, uid, depths, top, end)
        defs.append(more)
    ghost = _empty_run(barrel, top) if top > 4 else ""
    return Drawing(f"<defs>{''.join(defs)}</defs>{ghost}{whole}", spans, tuple(depths))


def _broken(
    barrel: Barrel,
    rng: Stream,
    whole: str,
    uid: str,
    depths: Sequence[float],
    top: float,
    end: float,
) -> tuple[str, str]:
    """Split the finished core along its fractures and knock the pieces out of line."""
    cracks = [_crack(barrel, rng.fork(f"crack{i}"), d) for i, d in enumerate(sorted(depths))]
    wide = barrel.radius + 30
    ceiling: list[Point] = [(-wide, top - 60), (wide, top - 60)]
    floor: list[Point] = [(-wide, end + 60), (wide, end + 60)]
    gap = 3.8
    defs = [f'<g id="{uid}w">{whole}</g>']
    voids, pieces = [], []
    nudge = rng.fork("offset")
    way = 1 if nudge.chance(0.5) else -1
    for i in range(len(cracks) + 1):
        upper = [(x, y + gap) for x, y in cracks[i - 1]] if i else ceiling
        lower = [(x, y - gap) for x, y in cracks[i]] if i < len(cracks) else floor
        clip = polygon([*upper, *reversed(lower)])
        defs.append(f'<clipPath id="{uid}p{i}"><path d="{clip}"/></clipPath>')
        shift = 0.0 if i == len(cracks) else way * nudge.between(4.5, 8)
        way = -way
        pieces.append(
            f'<use href="#{uid}w" clip-path="url(#{uid}p{i})" transform="translate({num(shift)})"/>'
        )
    for crack in cracks:
        inner = [(max(-barrel.radius, min(barrel.radius, x)), y) for x, y in crack]
        above = [(x, y - gap - 1.5) for x, y in inner]
        voids.append(polygon([*above, *((x, y + gap + 1.5) for x, y in reversed(inner))]))
    return f'<path fill="#0d0b09" d="{"".join(voids)}"/>{"".join(pieces)}', "".join(defs)


def _empty_run(barrel: Barrel, top: float) -> str:
    """The part of the run that came up empty, drawn as a dashed tube."""
    r, t = num(barrel.radius), num(barrel.tilt)
    return (
        '<g fill="none" stroke="currentColor" stroke-opacity=".55" stroke-width="1.2" '
        'stroke-dasharray="2 5" stroke-linecap="round">'
        f'<ellipse rx="{r}" ry="{t}"/><path d="M-{r} 0V{num(top)}M{r} 0V{num(top)}"/></g>'
    )
