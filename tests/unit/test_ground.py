"""The picture on the front page has to stay legible on any night, not just a tidy one."""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from datetime import UTC, date, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from assay.core_sample.lettering import width
from assay.record import Attempt, Finalist, Run
from assay.site.ground import (
    LAYOUTS,
    OVERBURDEN,
    Label,
    Layout,
    Stone,
    label_stones,
    lay_stones,
    picture,
)

TOP, RULER = 500.0, 96.0
TICKERS = ("GOOGL", "ABC", "BRK-B", "MMMM", "F", "WDFC", "NVR", "TXRH", "HRB", "CPRX")
# Finalists have at least 55, and there are never more than ten. Many share almost the same grade.
NIGHTS = st.one_of(
    st.lists(st.floats(55, 100), max_size=10),
    st.lists(st.floats(70, 80), min_size=5, max_size=10),
)


def night(grades: list[float], layout: Layout) -> tuple[list[Stone], list[Label], float]:
    finalists = [
        Finalist(ticker=ticker, name="Made up", grade=grade, struck=False, specimen="none")
        for ticker, grade in zip(TICKERS, sorted(grades, reverse=True), strict=False)
    ]
    stones = lay_stones(finalists, layout, TOP, float(layout.left or 72))
    ruler = RULER if layout.left else 54.0
    bar = TOP + 75 * layout.per_point
    return stones, label_stones(stones, layout, "strike bar 75", bar, ruler), bar


@given(NIGHTS, st.sampled_from(LAYOUTS))
def test_no_name_ever_covers_anything(grades: list[float], layout: Layout) -> None:
    stones, labels, bar = night(grades, layout)
    for name in labels:
        assert not any(name.box.touches(stone.box) for stone in stones)
        assert name.box.x1 <= layout.width - 8
        assert not name.box.y0 < bar < name.box.y1
    assert not any(a.box.touches(b.box) for a, b in itertools.combinations(labels, 2))


@given(NIGHTS, st.sampled_from(LAYOUTS))
def test_a_name_is_nearest_to_its_own_stone(grades: list[float], layout: Layout) -> None:
    stones, (_, *names), _ = night(grades, layout)

    def gap(name: Label, stone: Stone) -> float:
        across = max(name.box.x0 - stone.x, stone.x - name.box.x1, 0)
        down = max(name.box.y0 - stone.y, stone.y - name.box.y1, 0)
        return math.hypot(across, down)

    for name in names:
        nearest = min(stones, key=lambda stone: gap(name, stone))
        own = next(s for s in stones if s.finalist.ticker == name.words)
        assert gap(name, own) <= gap(name, nearest) + 3


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda layout: layout.name)
def test_an_ordinary_night_names_as_many_as_it_should(layout: Layout) -> None:
    _, (bar, *names), _ = night([66.1, 64.0, 62.3, 61.0, 58.8, 57.1, 55.2], layout)
    assert bar.words == "strike bar 75"
    assert [n.words for n in names] == list(TICKERS[: min(7, layout.named)])


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda layout: layout.name)
def test_the_reasons_do_not_run_into_the_grains(layout: Layout) -> None:
    for key, why, _ in OVERBURDEN:
        # A night on which a thousand companies could not be read is a failed one, and not drawn.
        most = "999" if key == "unreadable" else "4,444"
        room = layout.left - 24 if layout.left else layout.width - 28
        assert width(f"{most} {why}", layout.letter) <= room - 8, why


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda layout: layout.name)
@pytest.mark.parametrize("grades", [[], [100.0, 90.0, 71.3, 71.3, 55.0]], ids=["none", "twins"])
def test_every_grain_is_one_company(layout: Layout, grades: list[float]) -> None:
    """Finalists are drawn as stones instead, so together they come to everything surveyed."""
    away = {"penny": 7, "financial": 31, "small": 1}
    bands = Counter({4: 90, 9: 12, 14: 3} | dict.fromkeys((11, 18), 1))
    bands.update(min(19, int(g // 5)) for g in grades)
    run = Run(
        session=date(2026, 12, 28),
        attempts=(Attempt(at=datetime(2026, 12, 29, tzinfo=UTC), trigger="manual", healthy=True),),
        mode="shadow",
        config="made up",
        counts={"scanned": 39 + bands.total(), "drilled": bands.total()},
        turned_away=away,
        grades=tuple(bands[i] for i in range(20)),
        finalists=tuple(
            Finalist(ticker=ticker, name="Made up", grade=grade, struck=False, specimen="none")
            for ticker, grade in zip(TICKERS, grades, strict=False)
        ),
    )
    drawing = picture(run, 75, layout)
    grains = len(re.findall(r"m-?\d+ -?\d+h0|M\d+ \d+h0", drawing))
    assert grains + drawing.count("<circle") == run.counts["scanned"]
