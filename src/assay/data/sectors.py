"""Sectors from SIC codes, using the twelve industry groups defined by Fama and French.

The SEC assigns every filer an SIC code, so this needs no licensed classification. The ranges follow
Kenneth French's published definitions (mba.tuck.dartmouth.edu, "12 Industry Portfolios").
"""

from __future__ import annotations

from bisect import bisect_right

_GROUPS: dict[str, tuple[tuple[int, int], ...]] = {
    "Consumer staples": (
        (100, 999), (2000, 2399), (2700, 2749), (2770, 2799), (3100, 3199), (3940, 3989),
    ),
    "Consumer durables": (
        (2500, 2519), (2590, 2599), (3630, 3659), (3710, 3711), (3714, 3714), (3716, 3716),
        (3750, 3751), (3792, 3792), (3900, 3939), (3990, 3999),
    ),
    "Manufacturing": (
        (2520, 2589), (2600, 2699), (2750, 2769), (3000, 3099), (3200, 3569), (3580, 3629),
        (3700, 3709), (3712, 3713), (3715, 3715), (3717, 3749), (3752, 3791), (3793, 3799),
        (3830, 3839), (3860, 3899),
    ),
    "Energy": ((1200, 1399), (2900, 2999)),
    "Chemicals": ((2800, 2829), (2840, 2899)),
    "Technology": ((3570, 3579), (3660, 3692), (3694, 3699), (3810, 3829), (7370, 7379)),
    "Telecom": ((4800, 4899),),
    "Utilities": ((4900, 4949),),
    "Retail and wholesale": ((5000, 5999), (7200, 7299), (7600, 7699)),
    "Healthcare": ((2830, 2839), (3693, 3693), (3840, 3859), (8000, 8099)),
    "Financials": ((6000, 6999),),
}  # fmt: skip

OTHER = "Other industries"
UNKNOWN = "Unclassified"

_RANGES = sorted((lo, hi, name) for name, spans in _GROUPS.items() for lo, hi in spans)
_STARTS = [lo for lo, _, _ in _RANGES]

SECTORS: tuple[str, ...] = (*_GROUPS, OTHER)


def sector_of(sic: int | None) -> str:
    """The sector an SIC code belongs to."""
    if sic is None:
        return UNKNOWN
    i = bisect_right(_STARTS, sic) - 1
    if i >= 0 and sic <= _RANGES[i][1]:
        return _RANGES[i][2]
    return OTHER
