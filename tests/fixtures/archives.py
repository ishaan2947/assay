"""The invented market again, this time as the SEC's bulk archives would hold it.

Test data only. The formats copy the real files, including their less helpful habits.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import cached_property
from typing import Any

import httpx

from assay.data.edgar import Edgar
from assay.data.http import PoliteClient
from assay.demo import CONTACT, STORY_ENDS, DemoCompany, DemoMarket
from assay.market_calendar import next_session, sessions_between
from assay.research.library import CLOSES, DEALINGS, VOLUMES, Period, Shelf

VOLUME_HEADINGS = (
    "Date,Security,Ticker,McapRank,TurnRank,VolatilityRank,PriceRank,LitVol('000),OrderVol('000),"
    "Hidden,TradesForHidden,HiddenVol('000),TradeVolForHidden('000),Cancels,LitTrades"
)
SPY_CUSIP = "78462F103"


def zipped(**files: str | bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, content in files.items():
            bundle.writestr(name.replace("__", "."), content)
    return out.getvalue()


@dataclass
class Listing:
    """How one invented company's share appears in the archives."""

    company: DemoCompany
    #: Ticker and CUSIP, and the first day they applied.
    names: list[tuple[date, str, str]] = field(default_factory=list)
    split_on: date | None = None  # Four new shares for each old one.
    gone_after: date | None = None

    def __post_init__(self) -> None:
        if not self.names:
            self.names = [(date.min, self.company.ticker, f"{self.company.cik:09d}")]

    def name(self, day: date) -> tuple[str, str]:
        _, ticker, cusip = [x for x in self.names if x[0] <= day][-1]
        return ticker, cusip

    def printed(self, day: date) -> float:
        """The price in the shares of the day, before any later split."""
        times = 4 if self.split_on and day < self.split_on else 1
        return round(self.company.price(day) * times, 2)

    def trades_on(self, day: date) -> bool:
        return self.gone_after is None or day <= self.gone_after


class DemoArchives:
    """Serves the SEC's bulk files about the invented market, up to the last day of the tape."""

    def __init__(self, begins: date, ends: date, ordinary: int = 30) -> None:
        self.begins, self.ends = begins, ends
        self.market = DemoMarket(ordinary=ordinary)
        self.listings = {c.ticker: Listing(c) for c in self.market.cast}
        self.asked: list[str] = []
        #: Days on which the tape has no price for a ticker, as happens when nothing failed.
        self.silent: Callable[[str, date], bool] = lambda ticker, day: False

    def edgar(self) -> Edgar:
        transport = httpx.MockTransport(self.serve)
        client = PoliteClient("SEC EDGAR", per_second=1e6, attempts=1, transport=transport)
        return Edgar(CONTACT, client)

    def serve(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.asked.append(url)
        name = url.rsplit("/", 1)[-1]
        for shelf, build in (
            (CLOSES, self.closes), (VOLUMES, self.volumes), (DEALINGS, self.dealings),
        ):  # fmt: skip
            if url == shelf.page:
                return httpx.Response(200, text=self.page(shelf))
            if shelf.link.search(url):
                return httpx.Response(200, content=build(*shelf.covers(*self._parts(shelf, url))))
        if name == "companyfacts.zip":
            return httpx.Response(200, content=self.facts)
        if name == "submissions.zip":
            return httpx.Response(200, content=self.filings)
        return self.market.sec(request)

    @staticmethod
    def _parts(shelf: Shelf, url: str) -> tuple[str, ...]:
        match = shelf.link.search(url)
        assert match
        return match.groups()

    def page(self, shelf: Shelf) -> str:
        links = []
        for year in range(self.begins.year, self.ends.year + 1):
            if shelf is CLOSES:
                names = [
                    f"/files/data/fails/cnsfails{year}{month:02d}{half}.zip"
                    for month in range(1, 13)
                    for half in "ab"
                ]
            elif shelf is VOLUMES:
                names = [f"/files/opa/individual_security_{year}_q{q}.zip" for q in range(1, 5)]
                names[0] = names[0].replace("q1", "q10")  # As the real 2012 file is spelt.
            else:
                names = [f"/files/insiders/{year}q{q}_form345.zip" for q in range(1, 5)]
            links += [n for n in names if self._inside(shelf.covers(*self._parts(shelf, n)))]
        return "\n".join(f'<li><a href="{link}">ZIP</a></li>' for link in reversed(links))

    def _inside(self, period: Period) -> bool:
        return period[1] >= self.begins and period[0] <= self.ends

    # Prices and volumes

    def closes(self, start: date, end: date) -> bytes:
        """Rows are dated by settlement and carry the close of the session before."""
        lines = ["SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE"]
        before = start - timedelta(days=7)
        for day in sessions_between(before, end):
            settled = next_session(day)
            if not start <= settled <= end or day > self.ends:
                continue
            stamp = f"{settled:%Y%m%d}"
            lines.append(f"{stamp}|{SPY_CUSIP}|SPY|9|SPDR|{self.market.close('SPY', day):.2f}")
            for listing in self.listings.values():
                ticker, cusip = listing.name(day)
                if listing.trades_on(day) and not self.silent(listing.company.ticker, day):
                    price = listing.printed(day)
                    lines.append(f"{stamp}|{cusip}|{ticker}|120|DEMO | DATA|{price:.2f}")
        lines.append("Trailer record count 99")
        return zipped(cnsfails__txt="\r\n".join(lines))

    def volumes(self, start: date, end: date) -> bytes:
        lines = [VOLUME_HEADINGS]
        for day in sessions_between(start, min(end, self.ends)):
            lines.append(f"{day:%Y%m%d},ETF,SPY,10,9,1,9,50000,9,9,9,2000,9,9,9")
            for listing in self.listings.values():
                if listing.trades_on(day):
                    ticker = listing.name(day)[0]
                    lines.append(f"{day:%Y%m%d},Stock,{ticker},5,5,5,5,2000.5,9,9,9,499.5,9,9,9")
        return zipped(volumes__csv="\n".join(lines))

    # Insiders

    def dealings(self, start: date, end: date) -> bytes:
        """Everybody files something each quarter, which is how tickers can be told apart."""

        def when(day: date) -> str:
            return f"{day:%d-%b-%Y}".upper()

        filings = [
            "ACCESSION_NUMBER\tFILING_DATE\tPERIOD_OF_REPORT\tDOCUMENT_TYPE\tISSUERCIK\tISSUERNAME\t"
            "ISSUERTRADINGSYMBOL\tREMARKS\tAFF10B5ONE"
        ]
        owners = [
            "ACCESSION_NUMBER\tRPTOWNERCIK\tRPTOWNERNAME\tRPTOWNER_RELATIONSHIP\tRPTOWNER_TITLE"
        ]
        trades = [
            "ACCESSION_NUMBER\tNONDERIV_TRANS_SK\tTRANS_DATE\tTRANS_CODE\tTRANS_SHARES\t"
            "TRANS_PRICEPERSHARE\tSHRS_OWND_FOLWNG_TRANS"
        ]

        def report(
            listing: Listing, number: str, filed: date, traded: date, code: str, owner: int,
            title: str, shares: float, price: str,
        ) -> None:  # fmt: skip
            ticker = listing.name(filed)[0]
            filings.append(
                f"{number}\t{when(filed)}\t{when(traded)}\t4\t{listing.company.cik}\tDemo\t"
                f"NYSE: {ticker}\t\t0"
            )
            owners.append(f"{number}\t{owner}\tExample Pat\tOFFICER\t{title}")
            trades.append(f"{number}\t1\t{when(traded)}\t{code}\t{shares}\t{price}\t{shares * 3}")

        for listing in self.listings.values():
            company = listing.company
            grant = start + timedelta(days=20)
            if listing.trades_on(grant):
                number = f"{company.cik:010d}-{grant:%y}-1{grant.month:05d}"
                report(listing, number, grant, grant, "A", 7, "Director", 100, "")
            for i, p in enumerate(company.purchases):
                traded = STORY_ENDS - timedelta(days=p.days_ago)
                filed = traded + timedelta(days=2)
                if start <= filed <= end:
                    number = f"{company.cik:010d}-{filed:%y}-9{i:05d}"
                    owner, price = company.cik * 10 + i, f"{company.price(traded):.2f}"
                    report(listing, number, filed, traded, "P", owner, p.title, p.shares, price)
        return zipped(
            SUBMISSION__tsv="\n".join(filings),
            REPORTINGOWNER__tsv="\n".join(owners),
            NONDERIV_TRANS__tsv="\n".join(trades),
        )

    # Accounts and filing lists

    @cached_property
    def facts(self) -> bytes:
        out = {}
        for listing in self.listings.values():
            payload = listing.company.filer.payload()
            if listing.split_on:
                self._before_the_split(payload, listing.split_on)
            out[f"CIK{listing.company.cik:010d}.json"] = json.dumps(payload)
        return zipped(**out)

    @staticmethod
    def _before_the_split(payload: dict[str, Any], day: date) -> None:
        """Older reports count the old shares. The first ones after a split restate last year's."""
        cut = day.isoformat()
        for taxonomy in payload["facts"].values():
            for tag, body in taxonomy.items():
                if "Shares" not in tag:
                    continue
                for rows in body["units"].values():
                    by_end = {row["end"]: row for row in rows}
                    restated = []
                    for row in rows:
                        year_before = f"{int(row['end'][:4]) - 1}{row['end'][4:]}"
                        if row["filed"] >= cut and "start" in row and year_before in by_end:
                            old = by_end[year_before]
                            restated.append({**old, "filed": row["filed"], "form": row["form"]})
                    for row in rows:
                        if row["filed"] < cut:
                            row["val"] /= 4
                    rows += restated

    @cached_property
    def filings(self) -> bytes:
        """The real archive keeps a company's older filings in separate files."""
        out = {}
        for company in self.market.cast:
            payload = self.market._submissions(company)
            recent = payload["filings"]["recent"]
            older = {column: values[20:] for column, values in recent.items()}
            payload["filings"]["recent"] = {c: values[:20] for c, values in recent.items()}
            page = f"CIK{company.cik:010d}-submissions-001.json"
            payload["filings"]["files"] = [{"name": page}]
            out[f"CIK{company.cik:010d}.json"] = json.dumps(payload)
            out[page] = json.dumps(older)
        return zipped(**out)


def rename(listing: Listing, day: date, ticker: str, cusip: str) -> Listing:
    return replace(listing, names=[*listing.names, (day, ticker, cusip)])
