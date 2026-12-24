"""Who was who: tying tickers and CUSIPs to the companies behind them, as they were at the time.

A ticker names a different company from one decade to the next, and the SEC's own list only covers
companies that still exist. But every insider filing states the company's number and its ticker on
that day, so the filings together make a register of who used which ticker when.
"""

from __future__ import annotations

import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from pathlib import Path

import polars as pl

from assay.data.http import in_parallel
from assay.data.insiders import is_senior

_LABEL = re.compile(r"\b(NYSE|NASDAQ|AMEX|ARCA|OTC\w*|NMS)\b(\s*(AMERICAN|MKT|ARCA|GS|GM|CM))?")
_NOTHING = frozenset({"", "NA", "NONE", "NOTAPPLICABLE", "NOTLISTED", "PRIVATE", "UNKNOWN"})
#: Commas and the like separate tickers. A slash does too, unless one letter follows: BRK/B.
_BETWEEN = re.compile(r"[,;&|()\[\]\"]|\bAND\b|/(?=[A-Z]{2})")
_PUNCTUATION = re.compile(r"[^A-Z0-9]")

#: How far apart one ticker's last day and the next one's first can be for them to be one share.
_HANDOVER = (timedelta(days=15), timedelta(days=5))


def tickers_in(text: str) -> list[str]:
    """The tickers in whatever was typed on the form: "NYSE: BRK.A, BRK.B" gives BRKA and BRKB."""
    text = _LABEL.sub(" ", text.upper())
    if _PUNCTUATION.sub("", text) in _NOTHING:
        return []
    found = (_PUNCTUATION.sub("", part) for part in _BETWEEN.split(text))
    return [ticker for ticker in dict.fromkeys(found) if 1 <= len(ticker) <= 6]


def _table(bundle: zipfile.ZipFile, name: str, columns: Iterable[str]) -> pl.DataFrame:
    path = next(n for n in bundle.namelist() if n.rsplit("/", 1)[-1].upper() == f"{name}.TSV")
    return pl.read_csv(
        bundle.read(path),
        separator="\t",
        quote_char=None,
        infer_schema=False,
        encoding="utf8-lossy",
        truncate_ragged_lines=True,
    ).select(columns)


def _day(column: str) -> pl.Expr:
    return pl.col(column).str.to_date("%d-%b-%Y", strict=False)


def _number(column: str) -> pl.Expr:
    return pl.col(column).cast(pl.Float64, strict=False)


def read_dealings(archive: Path) -> tuple[pl.DataFrame, pl.DataFrame]:
    """The tickers companies went by, and what their insiders bought and sold on the market.

    The trades follow the same rules as :func:`assay.data.insiders.parse_form4`.
    """
    with zipfile.ZipFile(archive) as bundle:
        filings = _table(bundle, "SUBMISSION", ("*",))
        people = _table(
            bundle, "REPORTINGOWNER", ("ACCESSION_NUMBER", "RPTOWNERCIK", "RPTOWNER_TITLE")
        )
        moves = _table(
            bundle,
            "NONDERIV_TRANS",
            (
                "ACCESSION_NUMBER", "TRANS_DATE", "TRANS_CODE", "TRANS_SHARES",
                "TRANS_PRICEPERSHARE", "SHRS_OWND_FOLWNG_TRANS",
            ),
        )  # fmt: skip
    if "AFF10B5ONE" not in filings.columns:  # The box did not exist before 2023.
        filings = filings.with_columns(AFF10B5ONE=pl.lit(None, pl.String))
    filings = filings.select(
        "ACCESSION_NUMBER",
        "ISSUERTRADINGSYMBOL",
        cik=pl.col("ISSUERCIK").cast(pl.Int64, strict=False),
        filed=_day("FILING_DATE"),
        form=pl.col("DOCUMENT_TYPE"),
        planned=pl.col("AFF10B5ONE").str.to_lowercase().is_in(["1", "true"]).fill_null(False),
    ).drop_nulls(["cik", "filed"])

    typed = filings["ISSUERTRADINGSYMBOL"].drop_nulls().unique().to_list()
    spelled = pl.DataFrame(
        {"ISSUERTRADINGSYMBOL": typed, "ticker": [tickers_in(text) for text in typed]},
        schema={"ISSUERTRADINGSYMBOL": pl.String, "ticker": pl.List(pl.String)},
    )
    names = (
        filings.join(spelled, on="ISSUERTRADINGSYMBOL")
        .select("cik", "ticker", "filed")
        .explode("ticker")
        .drop_nulls()
    )

    titles = people["RPTOWNER_TITLE"].fill_null("").unique().to_list()
    ranks = pl.DataFrame(
        {"RPTOWNER_TITLE": titles, "senior": [is_senior(title) for title in titles]},
        schema={"RPTOWNER_TITLE": pl.String, "senior": pl.Boolean},
    )
    # Joint filings describe one trade by one group, so it is credited once, to the first owner.
    lead = (
        people.unique("ACCESSION_NUMBER", keep="first", maintain_order=True)
        .with_columns(pl.col("RPTOWNER_TITLE").fill_null(""))
        .join(ranks, on="RPTOWNER_TITLE")
    )
    trades = (
        moves.filter(pl.col("TRANS_CODE").is_in(["P", "S"]))
        .join(filings.filter(pl.col("form").is_in(["4", "4/A"])), on="ACCESSION_NUMBER")
        .filter(~(pl.col("planned") & (pl.col("TRANS_CODE") == "P")))
        .join(lead, on="ACCESSION_NUMBER")
        .select(
            "cik",
            "senior",
            "filed",
            owner=pl.col("RPTOWNERCIK").cast(pl.Int64, strict=False).fill_null(0),
            bought=pl.col("TRANS_CODE") == "P",
            traded=_day("TRANS_DATE"),
            shares=_number("TRANS_SHARES"),
            price=_number("TRANS_PRICEPERSHARE"),
            held_after=_number("SHRS_OWND_FOLWNG_TRANS"),
            accession=pl.col("ACCESSION_NUMBER"),
            amended=pl.col("form") == "4/A",
        )
        .drop_nulls(["traded", "shares", "price"])
        .filter(pl.col("shares") > 0, pl.col("price") > 0)
    )
    return names, trades


def dealings(archives: Iterable[Path]) -> tuple[pl.DataFrame, pl.DataFrame]:
    names, trades = zip(*in_parallel(read_dealings, archives, workers=4), strict=True)
    return pl.concat(names), pl.concat(trades).sort("cik", "traded")


def _quarter(column: str) -> pl.Expr:
    day = pl.col(column).dt
    return (day.year() * 4 + day.quarter()).cast(pl.Int32).alias("quarter")


def owners(names: pl.DataFrame, closes: pl.DataFrame) -> pl.DataFrame:
    """The company behind each CUSIP in each quarter, by majority of the insider filings."""
    slack = timedelta(days=60)
    spans = closes.group_by("cusip", "ticker").agg(
        first=pl.col("day").min(), last=pl.col("day").max()
    )
    votes = (
        names.join(spans, on="ticker")
        .filter(pl.col("filed").is_between(pl.col("first") - slack, pl.col("last") + slack))
        .group_by("cusip", "cik", _quarter("filed"))
        .len()
    )
    # A ticker mistyped once should not outvote the filings around it, so each one counts for half
    # a year either side as well.
    return (
        votes.join(pl.DataFrame({"shift": range(-2, 3)}, schema={"shift": pl.Int32}), how="cross")
        .with_columns(quarter=pl.col("quarter") + pl.col("shift"))
        .group_by("cusip", "quarter", "cik")
        .agg(pl.col("len").sum())
        .sort("cusip", "quarter", "len", "cik")
        .unique(["cusip", "quarter"], keep="last")
        .select("cusip", "quarter", "cik")
        .sort("quarter")
    )


def with_owner(rows: pl.DataFrame, owned: pl.DataFrame) -> pl.DataFrame:
    """Add the company's number to rows that have a ``day`` and a ``cusip``."""
    return (
        rows.with_columns(_quarter("day"))
        .sort("quarter")
        .join_asof(
            owned,
            on="quarter",
            by="cusip",
            strategy="nearest",
            tolerance=8,
            check_sortedness=False,
        )
        .drop("quarter")
    )


def lines(closes: pl.DataFrame, owned: pl.DataFrame) -> dict[str, tuple[str, ...]]:
    """Every CUSIP with those before and after it that were the same share, oldest first.

    A share gets a new CUSIP when its company renames itself, moves state or merges shares together.
    The old one stops within days of the new one starting, under the same ticker or the same owner.
    """
    whole = closes.group_by("cusip").agg(
        first=pl.col("day").min(),
        last=pl.col("day").max(),
        opened_as=pl.col("ticker").sort_by("day").first(),
        quotes=pl.len(),
    )
    owner = dict(
        with_owner(whole.select("cusip", day="last"), owned).select("cusip", "cik").iter_rows()
    )
    by_ticker: dict[str, list[tuple[date, int, str]]] = defaultdict(list)
    quotes = dict(whole.select("cusip", "quotes").iter_rows())
    uses = closes.group_by("cusip", "ticker").agg(last=pl.col("day").max())
    for cusip, ticker, last in uses.iter_rows():
        by_ticker[ticker].append((last, quotes[cusip], cusip))
    by_owner: dict[int, list[tuple[date, int, str]]] = defaultdict(list)
    last_day = {}
    for cusip, last in whole.select("cusip", "last").iter_rows():
        last_day[cusip] = last
        if owner[cusip] is not None:
            by_owner[owner[cusip]].append((last, quotes[cusip], cusip))

    before: dict[str, str] = {}
    after: dict[str, str] = {}
    early, late = _HANDOVER
    for cusip, first, ticker in whole.sort("first", "cusip").select(
        "cusip", "first", "opened_as"
    ).iter_rows():  # fmt: skip
        rivals = by_ticker[ticker], by_owner.get(owner[cusip] or -1, [])
        for group in rivals:
            fits = [
                (count, other)
                for last, count, other in group
                if other != cusip and first - early <= last <= first + late
            ]
            if fits:
                before[cusip] = max(fits)[1]
                if last_day[before[cusip]] <= first + late:
                    after.setdefault(before[cusip], cusip)
                break
    return {cusip: _follow(cusip, before)[:0:-1] + _follow(cusip, after) for cusip in quotes}


def _follow(start: str, step: Mapping[str, str]) -> tuple[str, ...]:
    path = [start]
    while path[-1] in step and step[path[-1]] not in path:
        path.append(step[path[-1]])
    return tuple(path)
