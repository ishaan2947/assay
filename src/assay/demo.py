"""An invented stock market, for trying ASSAY without any keys and for testing it end to end.

Nothing in here is real. The companies, people, filings and prices are all made up, and every page
built from them says so. They are served in the exact formats the SEC and Alpaca use, so the whole
system runs unmodified on top.
"""

from __future__ import annotations

import io
import json
import math
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import cached_property, lru_cache
from typing import Any

import httpx

from assay.core_sample.prng import Stream
from assay.data.desk import Desk
from assay.data.edgar import Edgar
from assay.data.http import PoliteClient
from assay.data.prices.alpaca import AlpacaPrices
from assay.market_calendar import is_session, previous_session, sessions_between

QUARTER_ENDS = ((3, 31), (6, 30), (9, 30), (12, 31))
CONTACT = "demo@example.com"


@dataclass
class DemoFiler:
    """Builds SEC-shaped "company facts" from a known truth, so results can be checked exactly.

    Quarterly reports state the quarter and the year to date for income, but only the year to date
    for cash flow. Annual reports state the full year and never the fourth quarter on its own.
    """

    first_year: int = 2018
    years: int = 6
    cik: int = 1
    name: str = "Demo Test Data Inc"
    #: Measure tag -> value for the n-th quarter, counting from zero.
    flows: dict[str, Callable[[int], float]] = field(default_factory=dict)
    balances: dict[str, Callable[[int], float]] = field(default_factory=dict)
    averages: dict[str, Callable[[int], float]] = field(default_factory=dict)
    cash_flow_tags: frozenset[str] = frozenset(
        {
            "NetCashProvidedByUsedInOperatingActivities",
            "PaymentsToAcquirePropertyPlantAndEquipment",
            "DepreciationDepletionAndAmortization",
        }
    )

    def quarter_end(self, n: int) -> date:
        month, day = QUARTER_ENDS[n % 4]
        return date(self.first_year + n // 4, month, day)

    def quarter_start(self, n: int) -> date:
        return self.quarter_end(n - 1) + timedelta(days=1) if n % 4 else self.year_start(n)

    def year_start(self, n: int) -> date:
        return date(self.first_year + n // 4, 1, 1)

    def filed(self, n: int) -> date:
        return self.quarter_end(n) + timedelta(days=55 if n % 4 == 3 else 35)

    @property
    def quarters(self) -> int:
        return self.years * 4

    def payload(self, until: date = date.max) -> dict[str, Any]:
        """Everything filed by ``until``, in the SEC's companyfacts format."""
        gaap: dict[str, Any] = {}
        dei: dict[str, Any] = {}

        def add(where: dict[str, Any], tag: str, unit: str, row: dict[str, Any], n: int) -> None:
            form = "10-K" if n % 4 == 3 else "10-Q"
            row |= {"form": form, "filed": self.filed(n).isoformat(), "accn": f"demo-{n}"}
            where.setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append(row)

        for n in range(self.quarters):
            if self.filed(n) > until:
                break
            end = self.quarter_end(n).isoformat()
            year_start = self.year_start(n).isoformat()
            for tag, value in self.flows.items():
                to_date = sum(value(i) for i in range(n - n % 4, n + 1))
                add(gaap, tag, "USD", {"start": year_start, "end": end, "val": to_date}, n)
                standalone = tag not in self.cash_flow_tags and n % 4 in (1, 2)
                if standalone:
                    start = self.quarter_start(n).isoformat()
                    add(gaap, tag, "USD", {"start": start, "end": end, "val": value(n)}, n)
            for tag, value in self.averages.items():
                start = year_start if n % 4 == 3 else self.quarter_start(n).isoformat()
                add(gaap, tag, "shares", {"start": start, "end": end, "val": value(n)}, n)
            for tag, value in self.balances.items():
                if tag == "EntityCommonStockSharesOutstanding":
                    cover = (self.filed(n) - timedelta(days=5)).isoformat()
                    add(dei, tag, "shares", {"end": cover, "val": value(n)}, n)
                else:
                    add(gaap, tag, "USD", {"end": end, "val": value(n)}, n)
        return {
            "cik": self.cik,
            "entityName": self.name,
            "facts": {"us-gaap": gaap, "dei": dei},
        }


def form4(
    *,
    code: str = "P",
    issuer: int = 1,
    owner: int = 501,
    title: str = "Chief Executive Officer",
    shares: float = 10_000,
    price: float = 41.25,
    held_after: float = 60_000,
    traded: date = date(2026, 3, 2),
    planned: bool = False,
    document_type: str = "4",
) -> bytes:
    """An insider's trade report in the layout EDGAR uses."""
    return f"""<SEC-DOCUMENT>0000000001-26-000001.txt : 20260304
<SEC-HEADER>CONFORMED SUBMISSION TYPE: 4</SEC-HEADER>
<DOCUMENT>
<TYPE>4
<TEXT>
<XML>
<?xml version="1.0"?>
<ownershipDocument>
  <schemaVersion>X0508</schemaVersion>
  <documentType>{document_type}</documentType>
  <periodOfReport>{traded}</periodOfReport>
  <aff10b5One>{int(planned)}</aff10b5One>
  <issuer>
    <issuerCik>{issuer:010d}</issuerCik>
    <issuerName>Demo Test Data Inc</issuerName>
    <issuerTradingSymbol>DEMO</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerCik>{owner:010d}</rptOwnerCik><rptOwnerName>Example Pat {owner}</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>0</isDirector><isOfficer>1</isOfficer>
      <officerTitle>{title}</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>{traded}</value></transactionDate>
      <transactionCoding>
        <transactionFormType>4</transactionFormType>
        <transactionCode>{code}</transactionCode>
      </transactionCoding>
      <transactionAmounts>
        <transactionShares><value>{shares}</value></transactionShares>
        <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>{held_after}</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
</XML>
</TEXT>
</DOCUMENT>
</SEC-DOCUMENT>""".encode()


@dataclass(frozen=True)
class Purchase:
    """Insiders buying: how many days before the end of the story, by whom, and how much."""

    days_ago: int
    title: str
    shares: float


@dataclass(frozen=True)
class DemoCompany:
    """One invented company and the story its numbers tell."""

    cik: int
    ticker: str
    name: str
    sic: int = 3571
    exchange: str = "NYSE"
    revenue: float = 900e6  # First quarter's revenue.
    growth: float = 0.012  # Per quarter.
    margin: float = 0.13
    margin_gain: float = 0.0  # Added to the margin over the final year.
    cash_share: float = 0.13  # Operating cash flow / revenue.
    capex_share: float = 0.05
    assets_per_revenue: float = 3.4  # Equity, in quarters of revenue.
    debt: float = 500e6
    debt_due: float = 40e6
    cash: float = 600e6
    share_growth: float = -0.002  # Per quarter.
    multiple: float = 19.0  # Market value / operating profit.
    path: tuple[tuple[int, float], ...] = ((9999, 1.0), (0, 1.0))  # (days ago, times multiple).
    purchases: tuple[Purchase, ...] = ()
    events: tuple[tuple[int, str, str], ...] = ()  # (days ago, form, items).
    warning: str = ""  # Text for its reports.

    @cached_property
    def filer(self) -> DemoFiler:
        def revenue(n: int) -> float:
            return round(self.revenue * (1 + self.growth) ** n)

        def share(of_revenue: float) -> Callable[[int], float]:
            return lambda n: round(revenue(n) * of_revenue)

        def operating(n: int) -> float:
            late = max(0, n - (YEARS * 4 - 6)) / 4
            return round(revenue(n) * (self.margin + self.margin_gain * min(1.0, late)))

        def shares(n: int) -> float:
            return round(100e6 * (1 + self.share_growth) ** n)

        return DemoFiler(
            first_year=FIRST_YEAR,
            years=YEARS,
            cik=self.cik,
            name=self.name,
            flows={
                "RevenueFromContractWithCustomerExcludingAssessedTax": revenue,
                "OperatingIncomeLoss": operating,
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItems"
                "NoncontrollingInterest": lambda n: round(operating(n) * 0.97),
                "IncomeTaxExpenseBenefit": lambda n: round(operating(n) * 0.2),
                "NetIncomeLoss": lambda n: round(operating(n) * 0.77),
                "NetCashProvidedByUsedInOperatingActivities": share(self.cash_share),
                "PaymentsToAcquirePropertyPlantAndEquipment": share(self.capex_share),
                "DepreciationDepletionAndAmortization": share(0.03),
                "InterestExpense": lambda _: round(self.debt * 0.0125),
            },
            balances={
                "CashAndCashEquivalentsAtCarryingValue": lambda n: self.cash + 5e6 * n,
                "LongTermDebtCurrent": lambda _: self.debt_due,
                "LongTermDebtNoncurrent": lambda _: self.debt - self.debt_due,
                "StockholdersEquity": share(self.assets_per_revenue),
                "Liabilities": lambda _: self.debt * 1.8,
                "EntityCommonStockSharesOutstanding": shares,
            },
            averages={"WeightedAverageNumberOfDilutedSharesOutstanding": shares},
        )

    @cached_property
    def _phase(self) -> float:
        return Stream(self.ticker).unit() * math.tau

    def price(self, day: date) -> float:
        """A smooth earnings trend, times a multiple that follows the story, plus small waves."""
        quarters = (day - date(FIRST_YEAR, 1, 1)).days / 91.3
        profit = 4 * self.revenue * (1 + self.growth) ** quarters * self.margin
        ago = max(0, (STORY_ENDS - day).days)
        level = self.path[0][1]
        for (far, start), (near, end) in zip(self.path, self.path[1:], strict=False):
            if far >= ago >= near:
                level = start + (end - start) * (far - ago) / max(1, far - near)
                break
        waves = 0.05 * math.sin(day.toordinal() / 47 + self._phase) + 0.015 * math.sin(
            day.toordinal() / 5.3 + 2 * self._phase
        )
        return float(round(profit / 100e6 * self.multiple * level * (1 + waves), 2))

    @cached_property
    def filings(self) -> tuple[tuple[date, str, str, str], ...]:
        """Date, form, 8-K items and accession of everything it ever files."""
        return tuple(self._file())

    def _file(self) -> Iterator[tuple[date, str, str, str]]:
        number = 0

        def accession(day: date) -> str:
            nonlocal number
            number += 1
            return f"{self.cik:010d}-{day:%y}-{number:06d}"

        for n in range(self.filer.quarters):
            day = self.filer.filed(n)
            results = day - timedelta(days=1)
            yield results, "8-K", "2.02,9.01", accession(results)
            yield day, "10-K" if n % 4 == 3 else "10-Q", "", accession(day)
        for ago, form, items in self.events:
            day = STORY_ENDS - timedelta(days=ago)
            yield day, form, items, accession(day)
        for i, purchase in enumerate(self.purchases):
            day = STORY_ENDS - timedelta(days=purchase.days_ago - 2)
            yield day, "4", "", f"{self.cik:010d}-{day:%y}-9{i:05d}"


_sessions = lru_cache(maxsize=256)(sessions_between)

FIRST_YEAR, YEARS = 2018, 9
STORY_ENDS = date(2026, 12, 28)

#: Fell hard in the spring, stopped falling in the summer, and the business never noticed.
_FELL = ((9999, 1.0), (330, 1.12), (175, 0.50), (0, 0.50))
_FELL_LATE = ((9999, 1.0), (330, 1.12), (45, 1.08), (30, 0.50), (0, 0.52))
_BOUGHT = (
    Purchase(70, "Chief Executive Officer", 60_000),
    Purchase(66, "Chief Financial Officer", 25_000),
    Purchase(52, "Director", 14_000),
    Purchase(41, "Director", 9_000),
)
_GEM: dict[str, Any] = {
    "growth": 0.036,
    "margin": 0.26,
    "margin_gain": 0.02,
    "cash_share": 0.30,
    "capex_share": 0.06,
    "multiple": 15.0,
    "path": _FELL,
    "purchases": _BOUGHT,
}

STORIES: tuple[dict[str, Any], ...] = (
    {"ticker": "DEMOA", "name": "Demo Anorthite Instruments", **_GEM},
    {"ticker": "DEMOB", "name": "Demo Basalt Bearings", **_GEM, "share_growth": 0.02},
    {
        "ticker": "DEMOC",
        "name": "Demo Calcite Optics",
        **_GEM,
        "purchases": (),
        "warning": "These conditions raise substantial doubt about the Company's ability to "
        "continue as a going concern.",
    },
    {"ticker": "DEMOD", "name": "Demo Dolerite Tools", **_GEM, "path": _FELL_LATE},
    {
        "ticker": "DEMOE",
        "name": "Demo Eclogite Systems",
        **_GEM,
        "events": ((200, "8-K", "4.02"),),
        "purchases": _BOUGHT[:2],
    },
    {"ticker": "DEMOF", "name": "Demo Feldspar Controls", **_GEM, "growth": 0.004, "purchases": ()},
    {
        "ticker": "DEMOG",
        "name": "Demo Gabbro Works",
        **_GEM,
        "margin": 0.12,
        "cash_share": 0.14,
        "debt": 4e9,
        "debt_due": 2.6e9,
        "cash": 300e6,
        "multiple": 21.0,
    },
    {"ticker": "DEMOH", "name": "Demo Hornfels Bank", "sic": 6022},
    {"ticker": "DEMOI", "name": "Demo Ilmenite Micro", "revenue": 9e6},
)
_ROCKS = (
    "Agate",
    "Amber",
    "Andesite",
    "Apatite",
    "Arkose",
    "Azurite",
    "Barite",
    "Beryl",
    "Biotite",
    "Borax",
    "Breccia",
    "Chalk",
    "Chert",
    "Chromite",
    "Cinnabar",
    "Coral",
    "Corundum",
    "Diorite",
    "Dolomite",
    "Dunite",
    "Epidote",
    "Flint",
    "Fluorite",
    "Galena",
    "Garnet",
    "Gneiss",
    "Graphite",
    "Greywacke",
    "Gypsum",
    "Halite",
    "Hematite",
    "Jasper",
    "Kaolin",
    "Kyanite",
    "Lignite",
    "Loess",
    "Magnetite",
    "Marble",
    "Marl",
    "Mica",
    "Monzonite",
    "Mudstone",
    "Obsidian",
    "Olivine",
    "Onyx",
    "Opal",
    "Peridotite",
    "Pumice",
    "Pyrite",
    "Rhyolite",
    "Rutile",
    "Schist",
    "Shale",
    "Slate",
    "Spinel",
    "Syenite",
    "Talc",
    "Topaz",
    "Tuff",
    "Zircon",
)


def companies(ordinary: int = len(_ROCKS)) -> tuple[DemoCompany, ...]:
    """The stories above, plus ordinary companies for them to stand out from."""
    cast = [DemoCompany(cik=1001 + i, **story) for i, story in enumerate(STORIES)]
    for i, rock in enumerate(_ROCKS[:ordinary]):
        r = Stream(f"demo-{rock}")
        cast.append(
            DemoCompany(
                cik=2001 + i,
                ticker=f"DX{chr(65 + i // 26)}{chr(65 + i % 26)}",
                name=f"Demo {rock} {r.pick(('Industries', 'Group', 'Holdings', 'Company'))}",
                exchange=r.pick(("NYSE", "Nasdaq")),
                revenue=r.between(300e6, 2_000e6),
                growth=r.between(-0.012, 0.03),
                margin=r.between(0.05, 0.2),
                cash_share=r.between(0.06, 0.2),
                capex_share=r.between(0.02, 0.07),
                debt=r.between(200e6, 1_500e6),
                share_growth=r.between(-0.006, 0.008),
                multiple=r.between(14, 30),
                path=((9999, 1.0), (300, r.between(0.9, 1.2)), (0, r.between(0.75, 1.25))),
            )
        )
    return tuple(cast)


class DemoMarket:
    """Serves the invented market over HTTP, showing only what was public on ``today``."""

    def __init__(self, today: date = STORY_ENDS, ordinary: int = len(_ROCKS)) -> None:
        self.today = today
        self.cast = companies(ordinary)
        self._by_cik = {c.cik: c for c in self.cast}
        self._by_ticker = {c.ticker: c for c in self.cast}

    # Clients that behave like the real ones

    def edgar(self) -> Edgar:
        return Edgar(CONTACT, self._client("SEC EDGAR", self.sec))

    def desk(self, folder: Any) -> Desk:
        return Desk(self.edgar(), folder)

    def prices(self) -> AlpacaPrices:
        return AlpacaPrices("demo", "demo", client=self._client("alpaca", self.alpaca))

    @staticmethod
    def _client(name: str, handler: Callable[[httpx.Request], httpx.Response]) -> PoliteClient:
        transport = httpx.MockTransport(handler)
        return PoliteClient(name, per_second=1e6, attempts=1, transport=transport)

    # The SEC

    def sec(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        name = path.rsplit("/", 1)[-1]
        if name == "company_tickers_exchange.json":
            rows = [[c.cik, c.name, c.ticker, c.exchange] for c in self.cast]
            fields = ["cik", "name", "ticker", "exchange"]
            return httpx.Response(200, json={"fields": fields, "data": rows})
        if name.startswith("CIK"):
            company = self._by_cik[int(name[3:13])]
            if "companyfacts" in path:
                return httpx.Response(200, json=company.filer.payload(until=self.today))
            return httpx.Response(200, json=self._submissions(company))
        if "daily-index" in path:
            return httpx.Response(200, text=self._index(name.split(".")[1]))
        if name == "fails-deliver-data":
            return httpx.Response(200, text=self._fails_page())
        if name.startswith("cnsfails"):
            return self._fails(name)
        if "/edgar/data/" in path:
            return self._document(int(path.split("/data/")[1].split("/")[0]), name)
        return httpx.Response(404)

    def _public(self, company: DemoCompany) -> list[tuple[date, str, str, str]]:
        return sorted((f for f in company.filings if f[0] <= self.today), reverse=True)

    def _submissions(self, company: DemoCompany) -> dict[str, Any]:
        filings = self._public(company)
        recent = {
            "form": [form for _, form, _, _ in filings],
            "filingDate": [day.isoformat() for day, _, _, _ in filings],
            "accessionNumber": [accession for _, _, _, accession in filings],
            "items": [items for _, _, items, _ in filings],
            "primaryDocument": ["report.htm" for _ in filings],
        }
        return {
            "cik": company.cik,
            "name": company.name,
            "sic": str(company.sic),
            "filings": {"recent": recent},
        }

    def _index(self, stamp: str) -> str:
        rows = [
            f"{c.cik}|{c.name}|{form}|{stamp}|edgar/data/{c.cik}/{accession}.txt"
            for c in self.cast
            for day, form, _, accession in c.filings
            if f"{day:%Y%m%d}" == stamp and day <= self.today
        ]
        return "\n".join(rows)

    @staticmethod
    def _fails_cover(stamp: str) -> tuple[date, date, date]:
        """The first and last day in a half-monthly price file, and the day it comes out."""
        first = date(int(stamp[:4]), int(stamp[4:6]), 1)
        following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
        if stamp[6] == "a":
            return first, first + timedelta(days=14), following
        last = following - timedelta(days=1)
        return first + timedelta(days=15), last, following + timedelta(days=14)

    def _fails_page(self) -> str:
        """The page that lists the price files. Like the real one, it keeps some of them apart."""
        links = []
        for month in range(FIRST_YEAR * 12, self.today.year * 12 + self.today.month):
            folder = "data/other/fails-deliver-data" if month % 5 else "data/fails-deliver-data"
            links += [
                f'<a href="/files/{folder}/cnsfails{stamp}.zip">{stamp}</a>'
                for stamp in (f"{month // 12}{month % 12 + 1:02d}{half}" for half in "ab")
                if self._fails_cover(stamp)[2] <= self.today
            ]
        return "\n".join(links)

    def _fails(self, name: str) -> httpx.Response:
        start, end, published = self._fails_cover(name[8:15])
        if self.today < published:
            return httpx.Response(404)
        lines = ["SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE"]
        for settled in _sessions(start, end):
            close_day = previous_session(settled)
            lines += [
                f"{settled:%Y%m%d}|000000000|{c.ticker}|100|DEMO DATA|{c.price(close_day):.2f}"
                for c in self.cast
            ]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(name.replace(".zip", ".txt"), "\r\n".join(lines))
        return httpx.Response(200, content=buffer.getvalue())

    def _document(self, cik: int, name: str) -> httpx.Response:
        company = self._by_cik[cik]
        for i, p in enumerate(company.purchases):
            if name.endswith(f"-9{i:05d}.txt"):
                day = STORY_ENDS - timedelta(days=p.days_ago)
                return httpx.Response(
                    200,
                    content=form4(
                        issuer=cik,
                        owner=cik * 10 + i,
                        title=p.title,
                        shares=p.shares,
                        price=company.price(day),
                        held_after=p.shares * 3,
                        traded=day,
                    ),
                )
        body = company.warning or "There were no unusual matters to report."
        return httpx.Response(200, text=f"<html><body><p>Demo data.</p><p>{body}</p></body></html>")

    # Alpaca

    def alpaca(self, request: httpx.Request) -> httpx.Response:
        asked = request.url.params
        start, end = date.fromisoformat(asked["start"]), date.fromisoformat(asked["end"])
        end = min(end, self.today)
        days = _sessions(start, end) if start <= end else []
        if asked["timeframe"] == "1Week":
            fridays: dict[date, date] = {}
            for day in days:
                fridays[day - timedelta(days=day.weekday())] = day
            stamps = list(fridays.items())
        else:
            stamps = [(day, day) for day in days]
        bars = {}
        for ticker in asked["symbols"].split(","):
            company = self._by_ticker.get(ticker)
            if company is None and ticker != "SPY":
                continue
            bars[ticker] = [
                {"t": f"{stamp}T05:00:00Z", "c": self.close(ticker, day), "v": 2_500_000}
                for stamp, day in stamps
            ]
        return httpx.Response(200, content=json.dumps({"bars": bars, "next_page_token": None}))

    def close(self, ticker: str, day: date) -> float:
        if ticker == "SPY":
            years = (day - date(FIRST_YEAR, 1, 1)).days / 365.25
            return float(round(270 * 1.09**years * (1 + 0.03 * math.sin(day.toordinal() / 61)), 2))
        return self._by_ticker[ticker].price(day)

    def sessions(self, *days_ago: int) -> list[date]:
        """Trading days near the given distances from the end of the story."""
        out = []
        for ago in days_ago:
            day = STORY_ENDS - timedelta(days=ago)
            while not is_session(day):
                day -= timedelta(days=1)
            out.append(day)
        return out
