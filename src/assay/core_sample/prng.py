"""A tiny random stream that gives the same numbers on every machine and Python version.

The standard library only promises a stable ``random()``; everything built on it may change between
releases. A core sample is a record, so its texture must be reproducible for good.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

_MASK = (1 << 64) - 1


class Stream:
    """SplitMix64, seeded from text."""

    def __init__(self, seed: str) -> None:
        self._seed = seed
        self._state = int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big")

    def fork(self, name: str) -> Stream:
        """An independent stream, so adding detail to one stratum never disturbs another."""
        return Stream(f"{self._seed}/{name}")

    def unit(self) -> float:
        self._state = (self._state + 0x9E3779B97F4A7C15) & _MASK
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK
        return ((z ^ (z >> 31)) >> 11) / (1 << 53)

    def between(self, low: float, high: float) -> float:
        return low + (high - low) * self.unit()

    def pick[T](self, options: Sequence[T]) -> T:
        return options[int(self.unit() * len(options))]

    def chance(self, probability: float) -> bool:
        return self.unit() < probability
