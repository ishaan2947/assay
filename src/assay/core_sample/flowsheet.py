"""The flowsheet: how a night's work passes through ASSAY, engraved on the same green plate.

Ore works draw their process as a sheet of machines joined by arrows. Here the ore is the market. It
narrows from thousands of companies to a single grain of gold, which most nights is not there.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from assay.config import LAYER_NAMES, Config
from assay.core_sample.geometry import Point, num, polygon, polyline
from assay.core_sample.lettering import Anchor, Engraver, width
from assay.core_sample.lithology import ROCKS
from assay.core_sample.plate import ENAMEL, ENAMEL_DEEP, GOLD, PAINT, PAINT_DIM, RED
from assay.core_sample.prng import Stream

Icon = Literal["filings", "prices", "record", "site", "email", "issue"]
Spot = tuple[float, float, Anchor]  # Where words go, and which end of them goes there.

TITLE = "How a night's work passes through ASSAY"
_FILINGS = ("accounts, filings,", "insider trades")

#: Outlines on a field 44 wide and 40 high.
_ICONS: dict[Icon, str] = {
    "filings": "M13 8V2h19l9 9v23h-8M32 2v9h9M3 8h20l9 9v21H3zM23 8v9h9M9 22h16M9 27h16M9 32h10",
    "prices": "M4 2v36h38M10 29l8-11 7 6 8-16 7 5",
    "record": "M2 5h40v30H2zM2 15h40M2 25h40",
    "site": "M2 4h40v32H2zM2 13h40M7 8.5h1M12 8.5h1M17 8.5h1M9 20h15M9 26h26M9 31h22",
    "email": "M2 6h40v28H2zM2 7l20 16L42 7",
    "issue": "M22 3a17 17 0 1 0 .1 0zM22 11v11M22 28v1",
}


@dataclass(frozen=True, slots=True)
class Card:
    """A place outside the works: where the ore comes from, or where the results go."""

    icon: Icon
    title: str
    notes: tuple[str, ...]
    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True, slots=True)
class Stage:
    """One machine in the works, and what it asks of a company."""

    name: str
    notes: tuple[str, str]
    grains: int


@dataclass(frozen=True, slots=True)
class Link:
    """An arrow, with the word that says when it is taken."""

    path: tuple[Point, ...]
    word: str = ""
    word_at: Spot = (0, 0, "middle")
    colour: str = PAINT
    dashed: bool = False


@dataclass(frozen=True, slots=True)
class Sheet:
    """Everything on one size of plate."""

    width: int
    height: int
    title: float  # Size of names.
    note: float  # Size of everything else.
    frame: tuple[float, float, float, float]
    frame_words: tuple[str, ...]
    frame_words_at: Spot
    #: The works' centre line starts here and runs right, or down on a narrow sheet.
    works: Point
    length: float
    mouth: float
    upright: bool
    words_from: float  # How far the stages' words stand from the centre line.
    cards: tuple[Card, ...]
    links: tuple[Link, ...]


def stages(config: Config, tests: int) -> tuple[Stage, ...]:
    return (
        Stage("Survey", ("every listed", "company"), 150),
        Stage("Drill", (f"{len(LAYER_NAMES)} layers", "of evidence"), 26),
        Stage("Acid test", (f"{tests} ways", "to fail"), 5),
        Stage("Strike", (f"{config.strike.min_grade:g} of 100,", "no vetoes"), 1),
    )


def wide() -> Sheet:
    """For a desk: the ore runs from left to right."""
    return Sheet(
        width=1180,
        height=620,
        title=26,
        note=20,
        frame=(322, 44, 556, 384),
        frame_words=("GitHub Actions, after every close",),
        frame_words_at=(600, 78, "middle"),
        works=(346, 214),
        length=508,
        mouth=214,
        upright=False,
        words_from=140,
        cards=(
            Card("filings", "SEC EDGAR", _FILINGS, 40, 92, 236, 116),
            Card("prices", "Alpaca", ("closing prices",), 40, 244, 236, 92),
            Card("email", "Email", ("sent by Resend",), 912, 168, 228, 92),
            Card("record", "The record", ("ledger, cores, sent mail",), 322, 488, 296, 92),
            Card("site", "Website", ("GitHub Pages",), 672, 488, 206, 92),
            Card("issue", "GitHub issue", ("never an email",), 912, 488, 228, 92),
        ),
        links=(
            Link(((276, 150), (300, 150), (300, 200), (340, 200))),
            Link(((276, 290), (300, 290), (300, 228), (340, 228))),
            Link(((860, 214), (906, 214)), "rarely", (1026, 152, "middle"), GOLD),
            Link(((480, 428), (480, 482)), "every night", (494, 464, "start")),
            Link(
                ((322, 534), (298, 534), (298, 394), (316, 394)),
                "read again the next night",
                (284, 470, "end"),
            ),
            Link(((618, 534), (666, 534))),
            Link(
                ((878, 394), (1026, 394), (1026, 482)),
                "if anything breaks",
                (1026, 378, "middle"),
                RED,
                dashed=True,
            ),
        ),
    )


def narrow() -> Sheet:
    """For a phone: the ore falls from top to bottom."""
    return Sheet(
        width=640,
        height=1286,
        title=33,
        note=26,
        frame=(36, 226, 568, 668),
        frame_words=("GitHub Actions,", "after every close"),
        frame_words_at=(320, 272, "start"),
        works=(174, 346),
        length=512,
        mouth=232,
        upright=True,
        words_from=146,
        cards=(
            Card("filings", "SEC EDGAR", _FILINGS, 36, 36, 294, 140),
            Card("prices", "Alpaca", ("closing prices",), 348, 36, 256, 140),
            Card("email", "Email", ("sent by Resend",), 36, 976, 280, 130),
            Card("record", "The record", ("ledger, cores", "and sent mail"), 334, 976, 270, 130),
            Card("issue", "GitHub issue", ("if a run fails",), 36, 1138, 280, 112),
            Card("site", "Website", ("GitHub Pages",), 334, 1138, 270, 112),
        ),
        links=(
            Link(((152, 176), (152, 340))),
            Link(((476, 176), (476, 202), (196, 202), (196, 340))),
            Link(((174, 864), (174, 970)), "rarely", (192, 944, "start"), GOLD),
            Link(((469, 894), (469, 970)), "every night", (454, 944, "end")),
            Link(((469, 1106), (469, 1132))),
            Link(((36, 820), (22, 820), (22, 1194), (32, 1194)), colour=RED, dashed=True),
        ),
    )


def _taper(t: float) -> float:
    """How much of the mouth is still open, a share ``t`` of the way along."""
    return 0.07 + 0.93 * float((1 - t) ** 1.7)


def _works(sheet: Sheet, steps: Sequence[Stage]) -> str:
    """The narrowing works, the screens between its stages, and what is left in each."""
    x0, y0 = sheet.works

    def place(along: float, across: float) -> Point:
        return (x0 + across, y0 + along) if sheet.upright else (x0 + along, y0 + across)

    cuts = [i / 24 for i in range(25)]
    half = sheet.mouth / 2
    wall = [place(t * sheet.length, -half * _taper(t)) for t in cuts]
    floor = [place(t * sheet.length, half * _taper(t)) for t in cuts]
    share, rng = 1 / len(steps), Stream("flowsheet")
    screens, grains = [], []
    for i, stage in enumerate(steps):
        if i:
            reach = half * _taper(i * share)
            ends = [place(i * share * sheet.length, side * reach) for side in (-1, 1)]
            screens.append(polyline(ends))
        if i == len(steps) - 1:
            break
        placed: list[Point] = []
        for _ in range(stage.grains * 40):
            t = (i + rng.between(0.06, 0.94)) * share
            along, across = t * sheet.length, rng.between(-1, 1) * (half * _taper(t) - 7)
            if all((along - a) ** 2 + (across - b) ** 2 > 90 for a, b in placed):
                placed.append((along, across))
                x, y = place(along, across)
                grains.append(f"M{num(x)} {num(y)}h.1")
            if len(placed) == stage.grains:
                break
    x, y = place(sheet.length * (1 - share / 2), 0)
    nugget = polygon([(x - 8, y - 1), (x - 3, y - 8), (x + 5, y - 6), (x + 8, y + 2), (x, y + 8)])
    return (
        f'<path d="{polygon([*wall, *reversed(floor)])}" fill="{ENAMEL_DEEP}"/>'
        f'<path d="{"".join(grains)}" stroke="{PAINT_DIM}" stroke-width="6.5" '
        'stroke-linecap="round" fill="none"/>'
        f'<path d="{"".join(screens)}" stroke="{PAINT}" stroke-width="2" stroke-dasharray="5 4" '
        f'fill="none"/><path d="{polyline(wall)}{polyline(floor)}" stroke="{PAINT}" '
        f'stroke-width="2.6" stroke-linejoin="round" fill="none"/>'
        f'<path d="{nugget}" fill="{GOLD}"/>'
    )


def _lines(ink: Engraver, sheet: Sheet, spot: Spot, text: Sequence[str], colour: str) -> None:
    """A name, with its notes below it."""
    x, y, anchor = spot
    ink.write(text[0], x, y, sheet.title, colour, anchor=anchor)
    for line, note in enumerate(text[1:], 1):
        ink.write(note, x, y + line * sheet.note * 1.32, sheet.note, PAINT_DIM, anchor=anchor)


def _words(ink: Engraver, sheet: Sheet, steps: Sequence[Stage]) -> None:
    x0, y0 = sheet.works
    for i, stage in enumerate(steps):
        along = (i + 0.5) * sheet.length / len(steps)
        spot: Spot = (
            (x0 + sheet.words_from, y0 + along - sheet.note * 0.8, "start")
            if sheet.upright
            else (x0 + along, y0 + sheet.words_from, "middle")
        )
        _lines(ink, sheet, spot, (stage.name, *stage.notes), GOLD if i == len(steps) - 1 else PAINT)


def room(card: Card, sheet: Sheet) -> float:
    """The width a card leaves for its words."""
    return card.w - _icon_space(sheet) - 12


def _icon_space(sheet: Sheet) -> float:
    return 14 + 44 * sheet.note / 20 * 0.86 + 12


def _card(ink: Engraver, sheet: Sheet, card: Card) -> str:
    size = sheet.note / 20 * 0.86
    block = sheet.title * 0.72 + len(card.notes) * sheet.note * 1.32
    top = card.y + (card.h - block) / 2 + sheet.title * 0.72
    spot: Spot = (card.x + _icon_space(sheet), top, "start")
    _lines(ink, sheet, spot, (card.title, *card.notes), PAINT)
    colour = GOLD if card.icon == "email" else RED if card.icon == "issue" else PAINT
    fill = "".join(
        f'<path d="M{3 + 7.6 * i:g} {row}h7.6v8h-7.6z" fill="{ROCKS[layer].base}"/>'
        for row, reach in ((6, 5), (16, 3), (26, 4))
        for i, layer in enumerate(tuple(reversed(LAYER_NAMES))[:reach])
    )
    return (
        f'<rect x="{num(card.x)}" y="{num(card.y)}" width="{num(card.w)}" height="{num(card.h)}" '
        f'rx="12" fill="{ENAMEL_DEEP}" stroke="{PAINT_DIM}" stroke-width="1.4"/>'
        f'<g transform="translate({num(card.x + 14)} {num(card.y + card.h / 2 - 20 * size)}) '
        f'scale({size:.3f})">{fill if card.icon == "record" else ""}<path d="{_ICONS[card.icon]}" '
        f'fill="none" stroke="{colour}" stroke-width="2.4" stroke-linecap="round" '
        'stroke-linejoin="round"/></g>'
    )


def _arrow(link: Link) -> str:
    (ax, ay), (bx, by) = link.path[-2:]
    reach = max(abs(bx - ax), abs(by - ay))
    dx, dy = (bx - ax) / reach, (by - ay) / reach
    head = [(bx, by), (bx - 13 * dx - 7 * dy, by - 13 * dy - 7 * dx),
            (bx - 13 * dx + 7 * dy, by - 13 * dy + 7 * dx)]  # fmt: skip
    shaft = [*link.path[:-1], (bx - 8 * dx, by - 8 * dy)]
    dashes = ' stroke-dasharray="7 6"' if link.dashed else ""
    return (
        f'<path d="{polyline(shaft)}" stroke="{link.colour}" stroke-width="2.4" '
        f'stroke-linejoin="round" fill="none"{dashes}/>'
        f'<path d="{polygon(head)}" fill="{link.colour}"/>'
    )


def flowsheet(config: Config, sheet: Sheet, tests: int) -> str:
    """Draw one flowsheet as a standalone SVG. ``tests`` is how many acid tests there are."""
    ink, steps = Engraver("f"), stages(config, tests)
    works = _works(sheet, steps)
    _words(ink, sheet, steps)
    cards = "".join(_card(ink, sheet, card) for card in sheet.cards)
    for link in sheet.links:
        if link.word:
            x, y, anchor = link.word_at
            colour = GOLD if link.colour == GOLD else PAINT
            ink.write(link.word, x, y, sheet.note, colour, anchor=anchor)
    x, y, anchor = sheet.frame_words_at
    for i, line in enumerate(sheet.frame_words):
        ink.write(line, x, y + i * sheet.note * 1.32, sheet.note, PAINT, anchor=anchor)
    fx, fy, fw, fh = map(num, sheet.frame)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {sheet.width} {sheet.height}" '
        f'width="{sheet.width}" height="{sheet.height}" role="img"><title>{TITLE}</title>'
        f'<rect width="{sheet.width}" height="{sheet.height}" rx="22" fill="{ENAMEL}"/>'
        f'<rect x="8" y="8" width="{sheet.width - 16}" height="{sheet.height - 16}" rx="16" '
        f'fill="none" stroke="{ENAMEL_DEEP}" stroke-width="2.4"/>'
        f'<rect x="{fx}" y="{fy}" width="{fw}" height="{fh}" rx="16" fill="none" '
        f'stroke="{PAINT_DIM}" stroke-width="1.4"/>{works}{cards}'
        f"{''.join(map(_arrow, sheet.links))}{ink.svg()}</svg>"
    )


def overflows(config: Config, sheet: Sheet, tests: int) -> list[str]:
    """Any words that do not fit where they have been put."""
    wrong = []
    for card in sheet.cards:
        space = room(card, sheet)
        wrong += [t for t in (card.title,) if width(t, sheet.title) > space]
        wrong += [t for t in card.notes if width(t, sheet.note) > space]
    x0, _ = sheet.works
    fx, _, fw, _ = sheet.frame
    space = fx + fw - x0 - sheet.words_from - 8 if sheet.upright else sheet.length / 4 - 4
    for stage in stages(config, tests):
        wrong += [t for t in (stage.name,) if width(t, sheet.title) > space]
        wrong += [t for t in stage.notes if width(t, sheet.note) > space]
    return wrong
