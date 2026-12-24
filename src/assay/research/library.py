"""The public files the replay is built from, fetched from the SEC once and kept on disk.

None of it needs a key or a licence, so anybody can repeat the whole study.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path
from urllib.parse import urljoin

from assay.data.edgar import WWW, Edgar
from assay.data.http import ProviderError, in_parallel
from assay.data.prices.sec import PAGE as CLOSES_PAGE

log = logging.getLogger(__name__)

_MARKETS = f"{WWW}/data-research/sec-markets-data"
#: Every fact in every company's accounts, and every company's list of filings.
FACTS_URL = f"{WWW}/Archives/edgar/daily-index/xbrl/companyfacts.zip"
FILINGS_URL = f"{WWW}/Archives/edgar/daily-index/bulkdata/submissions.zip"

Period = tuple[date, date]


def _month(year: int, month: int) -> date:
    return date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


def _half_month(year: str, month: str, half: str) -> Period:
    first, after = _month(int(year), int(month)), _month(int(year), int(month) + 1)
    middle = first + timedelta(days=15)
    return (first, middle - timedelta(days=1)) if half == "a" else (middle, after - timedelta(1))


def _quarter(year: str, quarter: str) -> Period:
    first = 3 * int(quarter) - 2
    return _month(int(year), first), _month(int(year), first + 3) - timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Shelf:
    """A series of files listed on one page of the SEC's site."""

    name: str
    page: str
    link: re.Pattern[str]
    covers: Callable[..., Period]

    def listed(self, page: str) -> dict[Period, str]:
        """Every file on the page, by the days it covers.

        Folders and spellings vary (one quarter is called "2012_q10"), so links are used exactly as
        the page gives them.
        """
        found: dict[Period, str] = {}
        for href in re.findall(r'href="([^"]+\.zip)"', page):
            match = self.link.search(href)
            if match:
                found.setdefault(self.covers(*match.groups()), urljoin(self.page, href))
        return found


CLOSES = Shelf(
    "closes", CLOSES_PAGE, re.compile(r"cnsfails(\d{4})(\d{2})([ab])(?:_\d+)?\.zip$"), _half_month
)
VOLUMES = Shelf(
    "volumes",
    f"{_MARKETS}/marketstructuredata-security",
    re.compile(r"individual_security_(\d{4})_q([1-4])0?\.zip$"),
    _quarter,
)
DEALINGS = Shelf(
    "dealings",
    f"{_MARKETS}/insider-transactions-data-sets",
    re.compile(r"(\d{4})q([1-4])_form345(?:_\d+)?\.zip$"),
    _quarter,
)


def stock(edgar: Edgar, shelf: Shelf, start: date, end: date, folder: Path) -> list[Path]:
    """Fetch every file on ``shelf`` that covers any of ``start`` to ``end``, oldest first.

    A hole in the series would quietly hide companies or prices, so it stops the study instead.
    """
    listed = shelf.listed(edgar.page(shelf.page))
    wanted = sorted(period for period in listed if period[0] <= end and period[1] >= start)
    for before, after in pairwise(wanted):
        if after[0] != before[1] + timedelta(days=1):
            gap = f"no {shelf.name} are listed between {before[1]} and {after[0]}"
            raise ProviderError("SEC", gap)
    if not wanted or wanted[0][0] > start:
        raise ProviderError("SEC", f"no {shelf.name} are listed from {start}")

    def fetch(period: Period) -> Path:
        path = folder / shelf.name / f"{period[0]:%Y%m%d}.zip"
        if not path.exists():
            edgar.client.save(listed[period], path)
        return path

    log.info("%s: %d files, %s to %s", shelf.name, len(wanted), wanted[0][0], wanted[-1][1])
    return in_parallel(fetch, wanted, workers=4)


def stock_bulk(edgar: Edgar, folder: Path) -> tuple[Path, Path]:
    """The two nightly archives: all company facts, and all filing lists."""

    def fetch(url: str) -> Path:
        path = folder / url.rsplit("/", 1)[-1]
        if not path.exists():
            log.info("fetching %s", path.name)
            edgar.client.save(url, path)
        return path

    facts, filings = in_parallel(fetch, (FACTS_URL, FILINGS_URL), workers=2)
    return facts, filings
