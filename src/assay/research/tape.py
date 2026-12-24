"""Closing prices and trading volumes for US shares, assembled from the SEC's own files.

Prices come from the fails-to-deliver files, which list a stock on any day somebody failed to
deliver it. For shares that trade actively that is most days. Volumes come from the SEC's market
structure files, which cover the ordinary shares and funds listed on an exchange each day. Together
they show the market as it stood, including every company that has since disappeared.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterable
from datetime import date
from pathlib import Path

import polars as pl

from assay.data.http import in_parallel
from assay.data.prices import sec

#: A price this many days old can still value a day's trading.
_STALE_DAYS = 10


def plain(column: str) -> pl.Expr:
    """A ticker without punctuation. One file writes BRK.B where another writes BRKB."""
    return pl.col(column).str.to_uppercase().str.replace_all(r"[^A-Z0-9]", "")


def read_volumes(archive: Path) -> pl.DataFrame:
    """The day, ticker and shares traded on the exchanges, for ordinary shares only."""
    with zipfile.ZipFile(archive) as bundle:
        tables = [
            _volume_table(bundle.read(name), f"{archive.name}/{name}")
            for name in bundle.namelist()
            if name.lower().endswith(".csv")
        ]
    if not tables:
        raise ValueError(f"{archive.name} holds no table")
    return pl.concat(tables)


def _volume_table(raw: bytes, source: str) -> pl.DataFrame:
    table = pl.read_csv(io.BytesIO(raw), infer_schema=False, encoding="utf8-lossy")
    # Headings look like "LitVol('000)", where the note in brackets gives the unit.
    columns = {re.sub(r"\(.*?\)|\W", "", name).lower(): name for name in table.columns}
    missing = {"date", "security", "ticker", "litvol", "hiddenvol"} - set(columns)
    if missing:
        raise ValueError(f"{source} has no {', '.join(sorted(missing))} among {table.columns}")

    def shares(column: str) -> pl.Expr:
        unit = 1000.0 if "'000" in columns[column] else 1.0
        return pl.col(columns[column]).cast(pl.Float64, strict=False).fill_null(0.0) * unit

    written = pl.col(columns["date"])
    return (
        table.filter(pl.col(columns["security"]).str.to_lowercase() == "stock")
        .select(
            day=pl.coalesce(
                written.str.to_date(style, strict=False)
                for style in ("%Y%m%d", "%Y-%m-%d", "%m/%d/%Y")
            ),
            ticker=plain(columns["ticker"]),
            shares=shares("litvol") + shares("hiddenvol"),
        )
        .drop_nulls()
    )


def volumes(archives: Iterable[Path]) -> pl.DataFrame:
    return pl.concat(in_parallel(read_volumes, archives, workers=4)).sort("ticker", "day")


def closes(archives: Iterable[Path], tickers: pl.Series, folder: Path) -> pl.DataFrame:
    """Every close of every security that ever traded under one of ``tickers``.

    Securities are followed by CUSIP, so one that was renamed or thrown off its exchange is still
    here afterwards, all the way down.
    """
    folder.mkdir(parents=True, exist_ok=True)

    def convert(archive: Path) -> Path:
        out = folder / f"{archive.stem}.parquet"
        if not out.exists():
            rows = sec.read(archive.read_bytes()).with_columns(ticker=plain("ticker"))
            rows.unique(["cusip", "day"], keep="last").write_parquet(out)
        return out

    parts = in_parallel(convert, archives, workers=4)
    everything = pl.scan_parquet(parts)
    wanted = everything.filter(pl.col("ticker").is_in(tickers.implode())).select("cusip").unique()
    return (
        everything.join(wanted, on="cusip", how="semi")
        .unique(["cusip", "day"], keep="last")
        .sort("cusip", "day")
        .collect()
    )


def liquid(
    traded: pl.DataFrame, closes: pl.DataFrame, days: Iterable[date], window: int
) -> pl.DataFrame:
    """Each security's close and median daily dollar volume on each of ``days``.

    Only trading on the exchanges is counted, so this understates how much a stock really trades.
    """
    priced = (
        traded.sort("day")
        .join_asof(
            closes.sort("day"),
            on="day",
            by="ticker",
            strategy="backward",
            tolerance=f"{_STALE_DAYS}d",
            check_sortedness=False,
        )
        .drop_nulls("cusip")
        .sort("cusip", "day")
        .with_columns(dollars=pl.col("shares") * pl.col("close"))
        .with_columns(dollars=pl.col("dollars").rolling_median(window).over("cusip"))
    )
    asked = pl.Series("day", sorted(days), dtype=pl.Date)
    return (
        priced.filter(pl.col("day").is_in(asked.implode()))
        .drop_nulls("dollars")
        .select("day", "cusip", "ticker", "close", "dollars")
        .sort("day", "cusip")
    )
