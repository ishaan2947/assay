"""Small helpers for writing numbers and dates the way a person would."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date


def money(amount: float) -> str:
    for size, word in ((1e9, "billion"), (1e6, "million")):
        if abs(amount) >= size:
            return f"${amount / size:,.1f} {word}"
    return f"${amount:,.0f}"


def whole_percent(share: float) -> str:
    return f"{share * 100:.0f}%"


def percent(share: float) -> str:
    """A percentage, with a decimal only when it says something."""
    points = round(share * 100, 1)
    return f"{points:.0f}%" if points == int(points) else f"{points:.1f}%"


def listed(items: Iterable[object]) -> str:
    """``a, b and c``."""
    *most, last = map(str, items)
    return f"{', '.join(most)} and {last}" if most else last


def day_text(day: date, *, year: bool = True) -> str:
    """A date such as ``4 Nov 2026``."""
    return f"{day.day} {day:%b %Y}" if year else f"{day.day} {day:%b}"
