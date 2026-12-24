from __future__ import annotations

import pytest

from assay.data.sectors import OTHER, UNKNOWN, sector_of


@pytest.mark.parametrize(
    ("sic", "sector"),
    [
        (3571, "Technology"),
        (7372, "Technology"),
        (2834, "Healthcare"),
        (2844, "Chemicals"),
        (1311, "Energy"),
        (3714, "Consumer durables"),
        (3715, "Manufacturing"),
        (5331, "Retail and wholesale"),
        (6021, "Financials"),
        (4911, "Utilities"),
        (4512, OTHER),
        (99, OTHER),
        (None, UNKNOWN),
    ],
)
def test_known_codes(sic: int | None, sector: str) -> None:
    assert sector_of(sic) == sector
