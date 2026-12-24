from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from assay.data.desk import Desk
from assay.data.edgar import Edgar, MissingContactError
from assay.data.http import PoliteClient
from tests.fixtures.filer import steady_grower
from tests.fixtures.form4 import form4

SESSION = date(2023, 11, 10)  # A Friday, after the third-quarter reports of 4 November.


class FakeSec:
    """The parts of EDGAR the desk uses. Test data only."""

    def __init__(self) -> None:
        self.asked: Counter[str] = Counter()
        self.indexes: dict[date, str] = {}
        self.filings: list[tuple[str, date, str]] = []
        self.documents: dict[str, bytes] = {}
        self.broken: set[str] = set()
        self.facts_until = date(2023, 6, 30)

    def facts(self) -> dict[str, Any]:
        payload = steady_grower().payload()
        for taxonomy in payload["facts"].values():
            for body in taxonomy.values():
                for unit, rows in body["units"].items():
                    body["units"][unit] = [
                        r for r in rows if date.fromisoformat(r["filed"]) <= self.facts_until
                    ]
        return payload

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        name = path.rsplit("/", 1)[-1]
        self.asked[name] += 1
        if name in self.broken:
            return httpx.Response(500)
        if "companyfacts" in path:
            return httpx.Response(200, json=self.facts() | {"cik": int(name[3:13])})
        if "submissions" in path:
            forms, days, accessions = zip(*self.filings, strict=True) if self.filings else ((),) * 3
            recent = {
                "form": forms,
                "filingDate": [d.isoformat() for d in days],
                "accessionNumber": accessions,
                "items": [""] * len(forms),
                "primaryDocument": ["doc.htm"] * len(forms),
            }
            cik = int(name[3:13])
            body = {"cik": cik, "name": "Demo", "sic": "3571", "filings": {"recent": recent}}
            return httpx.Response(200, content=json.dumps(body, default=str))
        if "daily-index" in path:
            for day, text in self.indexes.items():
                if f"{day:%Y%m%d}" in name:
                    return httpx.Response(200, text=text)
            return httpx.Response(403, text="<Code>AccessDenied</Code>")
        if name in self.documents:
            return httpx.Response(200, content=self.documents[name])
        return httpx.Response(404)


@pytest.fixture
def sec() -> FakeSec:
    return FakeSec()


def desk(sec: FakeSec, folder: Path) -> Desk:
    client = PoliteClient(
        "SEC EDGAR",
        per_second=1e6,
        attempts=1,
        transport=httpx.MockTransport(sec),
        sleep=lambda _: None,
    )
    return Desk(Edgar("tests@example.com", client), folder)


def index_line(cik: int, form: str) -> str:
    return f"{cik}|Demo|{form}|20231110|edgar/data/{cik}/0000000001-23-000009.txt\n"


ALL_WEEK = [date(2023, 11, d) for d in (6, 7, 8, 9, 10)]


def test_facts_are_fetched_once_and_then_kept(sec: FakeSec, tmp_path: Path) -> None:
    sec.indexes = dict.fromkeys(ALL_WEEK, "")
    assert desk(sec, tmp_path).refresh([1, 2], SESSION) == frozenset()
    again = desk(sec, tmp_path)
    assert again.refresh([1, 2], SESSION) == frozenset()
    assert sec.asked["CIK0000000001.json"] == 1
    assert again.indexed_through == SESSION
    book = again.book(1)
    assert book is not None
    assert book.last_report == date(2023, 5, 5)


def test_a_new_report_is_picked_up_from_the_index(sec: FakeSec, tmp_path: Path) -> None:
    sec.indexes = dict.fromkeys(ALL_WEEK[:4], "")
    desk(sec, tmp_path).refresh([1, 2], ALL_WEEK[3])
    sec.facts_until = SESSION
    sec.indexes[SESSION] = index_line(1, "10-Q") + index_line(2, "8-K")
    later = desk(sec, tmp_path)
    later.refresh([1, 2], SESSION)
    fresh, untouched = later.book(1), later.book(2)
    assert fresh is not None
    assert untouched is not None
    assert fresh.last_report == date(2023, 11, 4)
    assert untouched.last_report == date(2023, 5, 5)


def test_a_late_index_is_read_again_next_time(sec: FakeSec, tmp_path: Path) -> None:
    sec.indexes = dict.fromkeys(ALL_WEEK[:4], "")
    first = desk(sec, tmp_path)
    first.refresh([1], SESSION)
    assert first.indexed_through == ALL_WEEK[3]
    sec.facts_until = SESSION
    sec.indexes[SESSION] = index_line(1, "10-Q")
    monday = date(2023, 11, 13)
    sec.indexes[monday] = ""
    second = desk(sec, tmp_path)
    second.refresh([1], monday)
    book = second.book(1)
    assert second.indexed_through == monday
    assert book is not None
    assert book.last_report == date(2023, 11, 4)


def test_days_when_edgar_was_shut_do_not_hold_it_up(sec: FakeSec, tmp_path: Path) -> None:
    sec.indexes = {day: "" for day in ALL_WEEK if day != date(2023, 11, 6)}
    reader = desk(sec, tmp_path)
    reader.refresh([1], SESSION)
    assert reader.indexed_through == SESSION


def test_stale_facts_are_dropped_when_they_cannot_be_replaced(sec: FakeSec, tmp_path: Path) -> None:
    sec.indexes = dict.fromkeys(ALL_WEEK[:4], "")
    desk(sec, tmp_path).refresh([1], ALL_WEEK[3])
    sec.indexes[SESSION] = index_line(1, "10-Q")
    sec.broken.add("CIK0000000001.json")
    later = desk(sec, tmp_path)
    assert later.refresh([1], SESSION) == {1}
    assert later.book(1) is None


def test_the_filing_list_catches_facts_that_lag_behind(sec: FakeSec, tmp_path: Path) -> None:
    sec.indexes = dict.fromkeys(ALL_WEEK, "")
    sec.filings = [("10-Q", date(2023, 11, 4), "0000000001-23-000009")]
    reader = desk(sec, tmp_path)
    reader.refresh([1], SESSION)
    assert not reader.is_current(reader.company(1), SESSION)
    sec.facts_until = SESSION
    assert reader.is_current(reader.company(1), SESSION)


def test_insider_trades_are_read_once(sec: FakeSec, tmp_path: Path) -> None:
    sec.filings = [
        ("4", date(2023, 11, 2), "0000000001-23-000002"),
        ("4", date(2023, 3, 2), "0000000001-23-000001"),
    ]
    sec.documents["0000000001-23-000002.txt"] = form4(traded=date(2023, 11, 1))
    for _ in range(2):
        reader = desk(sec, tmp_path)
        trades = reader.trades(reader.company(1), SESSION, 90)
        assert trades is not None
        assert [t.accession for t in trades] == ["0000000001-23-000002"]
        assert (reader.forms_read, reader.forms_needed) == (1, 1)
    assert sec.asked["0000000001-23-000002.txt"] == 1


@pytest.mark.parametrize("problem", ["missing", "garbled"])
def test_one_unreadable_form_makes_the_whole_picture_unknown(
    sec: FakeSec, tmp_path: Path, problem: str
) -> None:
    sec.filings = [
        ("4", date(2023, 11, 2), "0000000001-23-000002"),
        ("4", date(2023, 11, 3), "0000000001-23-000003"),
    ]
    sec.documents["0000000001-23-000002.txt"] = form4(traded=date(2023, 11, 1))
    if problem == "garbled":
        sec.documents["0000000001-23-000003.txt"] = b"<XML><ownershipDocument></XML>"
    reader = desk(sec, tmp_path)
    assert reader.trades(reader.company(1), SESSION, 90) is None
    assert (reader.forms_read, reader.forms_needed) == (1, 2)


def test_a_refused_contact_address_stops_the_run(tmp_path: Path) -> None:
    client = PoliteClient(
        "SEC EDGAR",
        per_second=1e6,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(403, text="Your request: Undeclared Automated Tool")
        ),
    )
    reader = Desk(Edgar("tests@example.com", client), tmp_path)
    with pytest.raises(MissingContactError):
        reader.sic_codes([1, 2, 3])
