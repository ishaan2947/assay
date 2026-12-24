"""The data desk: a local copy of the SEC data the drill needs, kept up to date cheaply.

A company's figures only change when it files something, and the SEC lists every day's filings in an
index. So each run reads the new indexes and fetches again only the companies that reported.

Everything here is public domain and can be rebuilt from scratch. It lives in a cache, apart from
the permanent record, and losing it costs a slower run and nothing else.
"""

from __future__ import annotations

import gzip
import json
import logging
import threading
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from assay.data.edgar import PERIODIC, Company, Edgar, Filing, IndexRow
from assay.data.facts import REPORTS, FactBook
from assay.data.http import ProviderError, in_parallel
from assay.data.insiders import Trade, parse_form4

log = logging.getLogger(__name__)

_FORM4 = ("4", "4/A")
#: An index missing for this many days belongs to a day when EDGAR was shut, not a late one.
_INDEX_PATIENCE_DAYS = 4


def _read(path: Path) -> Any:
    return json.loads(gzip.decompress(path.read_bytes())) if path.exists() else None


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".tmp")
    scratch.write_bytes(gzip.compress(json.dumps(payload, separators=(",", ":")).encode(), 6))
    scratch.replace(path)  # A crash leaves either the old file or the new one, never half of one.


class Desk:
    """Company facts, SIC codes and insider trades, fetched once and then kept current."""

    def __init__(self, edgar: Edgar, folder: Path) -> None:
        self._edgar = edgar
        self._folder = folder
        saved = _read(folder / "desk.json.gz") or {}
        through = saved.get("indexed_through")
        self._indexed_through = date.fromisoformat(through) if through else None
        self._sic: dict[int, int | None] = {int(k): v for k, v in saved.get("sic", {}).items()}
        self._companies: dict[int, Company] = {}
        self._texts: dict[str, str] = {}
        self._lock = threading.Lock()
        self.forms_needed = 0
        self.forms_read = 0

    @property
    def indexed_through(self) -> date | None:
        return self._indexed_through

    def _save(self) -> None:
        through = self._indexed_through.isoformat() if self._indexed_through else None
        _write(self._folder / "desk.json.gz", {"indexed_through": through, "sic": self._sic})

    # Companies

    def company(self, cik: int) -> Company:
        """A company's filing list as it stands right now."""
        if cik not in self._companies:
            company = self._edgar.company(cik)
            with self._lock:
                self._companies[cik] = company
                self._sic[cik] = company.sic
        return self._companies[cik]

    def sic_codes(self, ciks: Iterable[int]) -> dict[int, int | None]:
        """Industry codes. A company whose code could not be fetched is left out."""
        ciks = list(ciks)
        unknown = [cik for cik in ciks if cik not in self._sic]
        if unknown:
            log.info("looking up the industry of %d companies", len(unknown))

        def look_up(cik: int) -> None:
            try:
                self.company(cik)
            except ProviderError as error:
                log.warning("CIK %d: %s", cik, error)

        in_parallel(look_up, unknown)
        if unknown:
            self._save()
        return {cik: self._sic[cik] for cik in ciks if cik in self._sic}

    # Facts

    def _facts_file(self, cik: int) -> Path:
        return self._folder / "facts" / f"{cik:010d}.json.gz"

    def _fetch_facts(self, cik: int) -> bool:
        try:
            raw = self._edgar.company_facts(cik)
        except ProviderError as error:
            log.warning("CIK %d: %s", cik, error)
            return False
        book = FactBook.from_json(raw) if raw else FactBook(cik, "", {})
        _write(self._facts_file(cik), book.to_compact())
        return True

    def _new_reports(self, session: date) -> tuple[set[int], date]:
        """Companies that reported since the last run, and how far the indexes reach."""
        reached = self._indexed_through or session - timedelta(days=7)
        filers: set[int] = set()
        unbroken = True
        for offset in range(1, (session - reached).days + 1):
            day = reached + timedelta(days=offset)
            if day.weekday() >= 5:
                continue
            rows = self._edgar.index(day)
            if rows is None and (session - day).days < _INDEX_PATIENCE_DAYS:
                log.info("the SEC index for %s is not out yet", day)
                unbroken = False
            filers.update(row.cik for row in rows or () if row.form in PERIODIC)
            if unbroken:
                self._indexed_through = day
        return filers, self._indexed_through or reached

    def refresh(self, ciks: Collection[int], session: date) -> frozenset[int]:
        """Bring facts up to date and return the companies whose facts could not be fetched."""
        before = self._indexed_through
        reported, reached = self._new_reports(session)
        self._indexed_through = before  # Only moves forward once the new facts are safely stored.
        for cik in reported.difference(ciks):
            self._facts_file(cik).unlink(missing_ok=True)
        wanted = [c for c in ciks if c in reported or not self._facts_file(c).exists()]
        log.info("fetching the accounts of %d companies", len(wanted))
        done = in_parallel(self._fetch_facts, wanted)
        failed = frozenset(cik for cik, ok in zip(wanted, done, strict=True) if not ok)
        for cik in failed:
            self._facts_file(cik).unlink(missing_ok=True)  # Out of date is worse than absent.
        self._indexed_through = reached
        self._save()
        return failed

    def book(self, cik: int) -> FactBook | None:
        saved = _read(self._facts_file(cik))
        return FactBook.from_compact(saved) if saved else None

    def is_current(self, company: Company, day: date) -> bool:
        """Whether our facts include the company's latest report, fetching them again if not.

        The SEC lists a filing at once but can take a little longer to publish its figures.
        """
        newest = company.latest(*REPORTS, by=day)
        for attempt in range(2):
            book = self.book(company.cik)
            if newest is None or (book and book.last_report and book.last_report >= newest.filed):
                return True
            if attempt == 0:
                self._fetch_facts(company.cik)
        return False

    # Insiders

    def trades(self, company: Company, day: date, window_days: int) -> list[Trade] | None:
        """Every open-market insider trade in the window, or None if any filing was unreadable."""
        since = day - timedelta(days=window_days)
        needed = [f for f in company.filings if f.form in _FORM4 and since < f.filed <= day]
        path = self._folder / "form4" / f"{company.cik:010d}.json.gz"
        known: dict[str, list[dict[str, Any]]] = _read(path) or {}
        complete = True
        for filing in needed:
            if filing.accession in known:
                continue
            try:
                raw = self._edgar.raw(IndexRow(filing.cik, filing.form, filing.accession))
                trades = parse_form4(raw, filing.filed, filing.accession)
            except (ProviderError, ET.ParseError, ValueError) as error:
                log.warning("%s: %s", filing.accession, error)
                complete = False
            else:
                known[filing.accession] = [trade.to_json() for trade in trades]
        kept = {f.accession: known[f.accession] for f in needed if f.accession in known}
        _write(path, kept)
        with self._lock:
            self.forms_needed += len(needed)
            self.forms_read += len(kept)
        if not complete:
            return None
        rows = (row for rows in kept.values() for row in rows)
        # A person can file about several companies, and only trades in this one count.
        return [t for t in map(Trade.from_json, rows) if t.issuer == company.cik]

    # Documents

    def text(self, filing: Filing) -> str:
        if filing.accession not in self._texts:
            self._texts[filing.accession] = self._edgar.text(filing)
        return self._texts[filing.accession]
