from __future__ import annotations

from datetime import date

import httpx
import pytest

from assay.data.edgar import (
    Company,
    Edgar,
    IndexRow,
    MissingContactError,
    parse_index,
    parse_listings,
    plain_text,
)
from assay.data.http import PoliteClient, ProviderError

INDEX = """Description:           Master Index of EDGAR Dissemination Feed
Last Data Received:    March 10, 2026

CIK|Company Name|Form Type|Date Filed|File Name
--------------------------------------------------------------------------------
1|DEMO TEST DATA INC|4|20260310|edgar/data/1/0000000009-26-000123.txt
1|DEMO TEST DATA INC|10-Q|20260310|edgar/data/1/0000000001-26-000007.txt
77|EXAMPLE PAT|4|20260310|edgar/data/77/0000000009-26-000123.txt
"""

SUBMISSIONS = {
    "cik": "0000000001",
    "name": "Demo Test Data Inc",
    "sic": "3571",
    "filings": {
        "recent": {
            "form": ["8-K", "10-K"],
            "filingDate": ["2026-03-01", "2026-02-20"],
            "accessionNumber": ["0000000001-26-000005", "0000000001-26-000003"],
            "items": ["2.02,9.01", ""],
            "primaryDocument": ["d8k.htm", "d10k.htm"],
        }
    },
}


def edgar(handler: object) -> Edgar:
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    return Edgar("ops@example.com", PoliteClient("sec", per_second=1e6, transport=transport))


def test_a_contact_address_is_required() -> None:
    with pytest.raises(MissingContactError, match="SEC_CONTACT_EMAIL"):
        Edgar("")


def test_the_index_lists_each_filing() -> None:
    rows = list(parse_index(INDEX))
    assert rows[0] == IndexRow(1, "4", "0000000009-26-000123")
    assert [r.form for r in rows] == ["4", "10-Q", "4"]
    assert rows[1].url.endswith("/edgar/data/1/0000000001-26-000007.txt")


def test_an_unpublished_index_is_not_an_empty_one() -> None:
    day = date(2026, 3, 10)
    denied = httpx.Response(403, text="<Error><Code>AccessDenied</Code></Error>")
    assert edgar(lambda _: denied).index(day) is None
    assert edgar(lambda _: httpx.Response(404)).index(day) is None
    assert edgar(lambda _: httpx.Response(200, text=INDEX)).index(day) != []


def test_being_turned_away_is_never_mistaken_for_a_quiet_day() -> None:
    blocked = httpx.Response(403, text="Request Originates from an Undeclared Automated Tool")
    with pytest.raises(MissingContactError, match="refused"):
        edgar(lambda _: blocked).index(date(2026, 3, 10))


def test_a_refusal_elsewhere_is_an_error_not_missing_data() -> None:
    with pytest.raises(ProviderError):
        edgar(lambda _: httpx.Response(403)).company_facts(1)
    assert edgar(lambda _: httpx.Response(404)).company_facts(1) is None


def test_a_company_and_its_filings() -> None:
    company = Company.from_json(SUBMISSIONS)
    assert (company.sic, company.name) == (3571, "Demo Test Data Inc")
    assert company.filings[0].items == ("2.02", "9.01")
    annual = company.latest("10-K")
    assert annual is not None
    assert annual.url.endswith("/data/1/000000000126000003/d10k.htm")
    assert company.latest("10-K", by=date(2026, 1, 1)) is None


def test_only_national_exchanges_are_surveyed() -> None:
    payload = {
        "fields": ["cik", "name", "ticker", "exchange"],
        "data": [
            [1, "Demo Test Data Inc", "DEMO", "Nasdaq"],
            [2, "Pink Sheet Example", "PINK", "OTC"],
            [3, "No Exchange Example", "NONE", None],
        ],
    }
    assert [x.ticker for x in parse_listings(payload)] == ["DEMO"]


def test_filing_text_drops_markup_and_hidden_data() -> None:
    html = "<style>p{}</style><ix:header>secret</ix:header><p>Substantial&nbsp;doubt<br/>about</p>"
    assert plain_text(html) == "Substantial doubt about"
