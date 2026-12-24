"""The SEC's EDGAR system: company facts, filing lists, daily indexes and documents.

EDGAR allows ten requests a second and asks automated tools to identify themselves with a contact
address. ASSAY stays at eight and reads the address from the environment, never from this repo.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from html import unescape
from typing import Any

import httpx

from assay.data.http import NotFoundError, PoliteClient, ProviderError

DATA = "https://data.sec.gov"
WWW = "https://www.sec.gov"
REQUESTS_PER_SECOND = 8.0

#: Forms that carry new financial statements.
PERIODIC = frozenset({"10-K", "10-Q", "10-K/A", "10-Q/A", "10-KT", "10-QT", "20-F", "40-F"})
_LISTED_ON = frozenset({"Nasdaq", "NYSE"})  # The SEC files NYSE American and Arca under NYSE.


class MissingContactError(RuntimeError):
    """The SEC requires a contact address, and none was given or the one given was refused."""


@dataclass(frozen=True, slots=True)
class Listing:
    cik: int
    ticker: str
    name: str


@dataclass(frozen=True, slots=True)
class IndexRow:
    """One line of a daily index."""

    cik: int
    form: str
    accession: str

    @property
    def url(self) -> str:
        return f"{WWW}/Archives/edgar/data/{self.cik}/{self.accession}.txt"


@dataclass(frozen=True, slots=True)
class Filing:
    cik: int
    form: str
    filed: date
    accession: str
    items: tuple[str, ...]
    document: str

    @property
    def url(self) -> str:
        """The page a person would read."""
        folder = self.accession.replace("-", "")
        return f"{WWW}/Archives/edgar/data/{self.cik}/{folder}/{self.document}"


@dataclass(frozen=True, slots=True)
class Company:
    cik: int
    name: str
    sic: int | None
    filings: tuple[Filing, ...]  # Newest first.

    def latest(self, *forms: str, by: date | None = None) -> Filing | None:
        return next(
            (f for f in self.filings if f.form in forms and (by is None or f.filed <= by)), None
        )

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> Company:
        """Read the SEC's submissions format."""
        cik = int(payload["cik"])
        recent = payload.get("filings", {}).get("recent", {})
        columns = ("form", "filingDate", "accessionNumber", "items", "primaryDocument")
        rows = zip(*(recent.get(column, []) for column in columns), strict=True)
        filings = tuple(
            Filing(
                cik=cik,
                form=form,
                filed=date.fromisoformat(filed),
                accession=accession,
                items=tuple(x.strip() for x in items.split(",") if x.strip()),
                document=document,
            )
            for form, filed, accession, items, document in rows
        )
        sic = str(payload.get("sic") or "")
        return cls(cik, str(payload.get("name", "")), int(sic) if sic.isdigit() else None, filings)


def parse_listings(payload: Mapping[str, Any]) -> list[Listing]:
    """Companies with shares on a national exchange, from the SEC's ticker file."""
    fields = payload["fields"]
    rows = (dict(zip(fields, row, strict=True)) for row in payload["data"])
    return [
        Listing(int(row["cik"]), str(row["ticker"]).upper(), str(row["name"]))
        for row in rows
        if row["exchange"] in _LISTED_ON and row["ticker"]
    ]


_ACCESSION = re.compile(r"(\d{10}-\d{2}-\d{6})")


def parse_index(text: str) -> Iterator[IndexRow]:
    """Rows of a pipe-separated daily "master" index."""
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) != 5 or not parts[0].isdigit():
            continue
        accession = _ACCESSION.search(parts[4])
        if accession:
            yield IndexRow(int(parts[0]), parts[2].strip(), accession.group(1))


_DROP = re.compile(r"(?is)<(script|style|ix:header)\b.*?</\1>")
_TAG = re.compile(r"(?s)<[^>]+>")
_SPACE = re.compile(r"\s+")


def plain_text(html: str) -> str:
    """Readable text from a filing's HTML, on one line."""
    return _SPACE.sub(" ", unescape(_TAG.sub(" ", _DROP.sub(" ", html)))).strip()


class Edgar:
    """A polite reader of EDGAR."""

    def __init__(self, contact: str, client: PoliteClient | None = None) -> None:
        if "@" not in contact:
            raise MissingContactError(
                "The SEC asks automated tools for a contact email. Set SEC_CONTACT_EMAIL."
            )
        self._client = client or PoliteClient(
            "SEC EDGAR",
            headers={"User-Agent": f"ASSAY Research {contact}", "Accept-Encoding": "gzip, deflate"},
            per_second=REQUESTS_PER_SECOND,
            timeout=60,
        )

    @property
    def client(self) -> PoliteClient:
        return self._client

    def _get(self, url: str) -> httpx.Response:
        try:
            return self._client.request("GET", url)
        except ProviderError as error:
            if "Undeclared Automated Tool" in error.body:
                raise MissingContactError(
                    "The SEC refused the contact address in SEC_CONTACT_EMAIL. "
                    "It needs a real one that can receive mail."
                ) from error
            raise

    def page(self, url: str) -> str:
        """Any page on the SEC's site, as it was sent."""
        return self._get(url).text

    def listings(self) -> list[Listing]:
        return parse_listings(self._get(f"{WWW}/files/company_tickers_exchange.json").json())

    def company_facts(self, cik: int) -> dict[str, Any] | None:
        """Raw XBRL facts, or None for a company that has never filed any."""
        try:
            payload: dict[str, Any] = self._get(
                f"{DATA}/api/xbrl/companyfacts/CIK{cik:010d}.json"
            ).json()
        except NotFoundError:
            return None
        return payload

    def company(self, cik: int) -> Company:
        return Company.from_json(self._get(f"{DATA}/submissions/CIK{cik:010d}.json").json())

    def index(self, day: date) -> list[IndexRow] | None:
        """Everything filed on ``day``, or None if that index has not been published."""
        quarter = (day.month - 1) // 3 + 1
        url = f"{WWW}/Archives/edgar/daily-index/{day.year}/QTR{quarter}/master.{day:%Y%m%d}.idx"
        try:
            text = self._get(url).text
        except NotFoundError:
            return None
        except ProviderError as error:
            # EDGAR's file store answers 403 both for a file that does not exist yet and for a
            # visitor it has turned away. Only the first of those means "not published".
            if error.status == 403 and "AccessDenied" in error.body:
                return None
            raise
        return list(parse_index(text))

    def raw(self, row: IndexRow) -> bytes:
        return self._get(row.url).content

    def text(self, filing: Filing) -> str:
        return plain_text(self._get(filing.url).text)
