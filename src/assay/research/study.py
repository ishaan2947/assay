"""The whole study, from the SEC's archives to a page of results.

The thresholds were fixed before this file existed. The study runs twice. The development period
exists to find mistakes in the machinery and is given no price from after it ends. The held-out
period is then scored once, and whatever it says is published.
"""

from __future__ import annotations

import logging
import os
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

from assay.config import LAYER_NAMES, Config
from assay.data.edgar import Edgar, Filing
from assay.data.http import ProviderError, in_parallel
from assay.ops.outbox import Letter, Outbox
from assay.research import library, register, summary, tape
from assay.research.outcomes import Market
from assay.research.quotes import Days, Quotes
from assay.research.replay import (
    Archive,
    Crew,
    Job,
    Trial,
    Verdict,
    finalists,
    sessions_array,
    survey_days,
)
from assay.research.summary import Find, Period, Results

log = logging.getLogger(__name__)

#: The SEC's half-monthly price files begin here, and its volume files in 2012. Companies began to
#: file accounts a computer can read between 2009 and 2011, so by 2013 three years are on record.
TAPE_BEGINS = date(2009, 7, 1)
STUDY_BEGINS = date(2013, 1, 1)
VOLUMES_BEGIN = date(2012, 1, 1)


class StudyError(RuntimeError):
    """Doing as asked would make the study's results worth less."""


def check_order(period: Period, out: Path, config: Config) -> None:
    """Score the held-out years once, and only after the same thresholds have been rehearsed."""
    if period == "development":
        return
    if (out / "held-out.json").exists():
        raise StudyError(
            f"{out / 'held-out.json'} already holds the result, and those years are scored once. "
            "To repeat the study for yourself, give another folder"
        )
    rehearsal = out / "development.json"
    if not rehearsal.exists() or Results.load(rehearsal).config != config.fingerprint():
        raise StudyError("run the development years first, with the thresholds as they are now")


def _public_run() -> str | None:
    """Where the log of this run can be read, when it is running on GitHub."""
    server, name, number = (
        os.environ.get(f"GITHUB_{word}") for word in ("SERVER_URL", "REPOSITORY", "RUN_ID")
    )
    return f"{server}/{name}/actions/runs/{number}" if server and name and number else None


@dataclass(frozen=True, slots=True)
class Material:
    """The public record, gathered and joined up, ready to be drilled."""

    archive: Archive
    days: list[date]
    jobs: list[Job]
    tickers: dict[tuple[date, int], str]
    turned_away: Counter[str]
    linked: float


@dataclass(slots=True)
class Study:
    edgar: Edgar
    folder: Path
    config: Config
    tape_begins: date = TAPE_BEGINS
    volumes_begin: date = VOLUMES_BEGIN
    study_begins: date = STUDY_BEGINS
    today: date = field(default_factory=date.today)

    def _span(self, period: Period) -> tuple[date, date]:
        """The first and last day a find may be made."""
        ends = self.config.backtest.development_end
        if period == "development":
            return self.study_begins, ends
        return ends + timedelta(days=1), self.today

    def gather(self, period: Period) -> Material:
        """Fetch what is missing, then work out who traded, how much, and which company it was."""
        start, end = self._span(period)
        raw = self.folder / "raw"
        facts, filings = library.stock_bulk(self.edgar, raw)
        price_files = library.stock(self.edgar, library.CLOSES, self.tape_begins, end, raw)
        volume_files = library.stock(self.edgar, library.VOLUMES, self.volumes_begin, end, raw)
        dealing_files = library.stock(self.edgar, library.DEALINGS, self.tape_begins, end, raw)

        traded = tape.volumes(volume_files)
        benchmark = self.config.ledger.benchmark
        tickers = pl.concat([traded["ticker"].unique(), pl.Series("ticker", [benchmark])])
        closes = tape.closes(price_files, tickers, self.folder / "closes")
        names, trades = register.dealings(dealing_files)
        log.info("%d prices, %d volumes, %d trades", closes.height, traded.height, trades.height)

        owned = register.owners(names, closes)
        until = min(end, _last(traded), _last(names, "filed"))
        days = [day for day in survey_days(start, until) if day <= until]
        liquid = register.with_owner(
            tape.liquid(traded, closes, days, self.config.survey.liquidity_window), owned
        )
        chosen, turned_away, linked = self._gate(liquid)
        sessions = sessions_array(self.tape_begins, _last(closes) + timedelta(days=10))
        market = Market(_benchmark(closes, benchmark), sessions)
        archive = Archive(facts, filings, self.config, market, min(end, _last(closes)))
        family = register.lines(closes, owned)
        jobs = _jobs(chosen, closes, family, trades)
        tickers_by_day = {
            (day, cik): ticker
            for day, cik, ticker in chosen.select("day", "cik", "ticker").iter_rows()
        }
        return Material(archive, days, jobs, tickers_by_day, turned_away, linked)

    def _gate(self, liquid: pl.DataFrame) -> tuple[pl.DataFrame, Counter[str], float]:
        """The survey's own rules: one share class each, no penny stocks, nothing illiquid."""
        rules = self.config.survey
        everything = float(liquid["dollars"].sum())
        known = liquid.drop_nulls("cik")
        best = known.sort("dollars", "cusip").unique(["day", "cik"], keep="last")
        pricey = best.filter(pl.col("close") >= rules.min_price_usd)
        chosen = pricey.filter(pl.col("dollars") >= rules.min_median_dollar_volume)
        turned_away = Counter(
            {
                "unidentified": liquid.height - known.height,
                "penny": best.height - pricey.height,
                "illiquid": pricey.height - chosen.height,
            }
        )
        return chosen.sort("cik", "day"), turned_away, float(known["dollars"].sum()) / everything

    def run(self, period: Period) -> tuple[Results, pl.DataFrame]:
        """Replay one period. Returns the results, and every finalist with its reasons."""
        material = self.gather(period)
        log.info("drilling %d companies over %d weeks", len(material.jobs), len(material.days))
        with Crew(material.archive) as crew:
            drilled, turned_away = crew.drill(material.jobs)
            graded = crew.compare(drilled)
            best = finalists(graded, self.config)
            log.info("%d stock-weeks drilled, %d finalists", graded.height, best.height)
            jobs = {job.cik: job for job in material.jobs}
            rows: dict[int, list[dict[str, object]]] = defaultdict(list)
            for row in best.to_dicts():
                rows[row["cik"]].append(row)
            trials = crew.try_finalists([(jobs[cik], mine) for cik, mine in rows.items()])
        verdicts = self._read_and_judge(trials)
        found = best.join(
            pl.DataFrame(
                [
                    {
                        "day": trial.sample.day,
                        "cik": trial.sample.company.cik,
                        "name": trial.sample.company.name,
                        "vetoed": verdict.vetoed,
                        "struck": not verdict.reasons,
                        "reasons": "; ".join(verdict.reasons),
                    }
                    for (trial, _), verdict in zip(trials, verdicts, strict=True)
                ],
                schema={
                    "day": pl.Date, "cik": pl.Int64, "name": pl.String,
                    "vetoed": pl.Boolean, "struck": pl.Boolean, "reasons": pl.String,
                },
            ),
            on=["day", "cik"],
        )  # fmt: skip
        tickers = [material.tickers[key] for key in found.select("day", "cik").iter_rows()]
        found = found.with_columns(ticker=pl.Series(tickers, dtype=pl.String)).sort("day", "cik")
        turned_away += material.turned_away
        return self._add_up(period, material, graded, found, turned_away), found

    def _read_and_judge(self, trials: list[tuple[Trial, Verdict]]) -> list[Verdict]:
        """Finish the acid test on whatever is left, by reading the filings themselves."""
        texts: dict[str, str | None] = {}

        def read(filing: Filing) -> str:
            if filing.accession not in texts:
                try:
                    texts[filing.accession] = self.edgar.text(filing)
                except ProviderError as error:
                    log.warning("%s: %s", filing.accession, error)
                    texts[filing.accession] = None
            text = texts[filing.accession]
            if text is None:
                raise ProviderError("SEC EDGAR", f"{filing.accession} could not be read")
            return text

        def finish(one: tuple[Trial, Verdict]) -> Verdict:
            trial, verdict = one
            return verdict if verdict.vetoed else trial.verdict(read, self.config)

        done = in_parallel(finish, trials)
        log.info("read %d filings", len(texts))
        return done

    def _add_up(
        self, period: Period, material: Material, graded: pl.DataFrame, found: pl.DataFrame,
        turned_away: Counter[str],
    ) -> Results:  # fmt: skip
        terms = summary.Terms(
            material.days[0],
            material.days[-1],
            tuple(self.config.backtest.holding_days),
            self.config.backtest.cost_bps_per_side,
            self.config.ledger.min_results_to_average,
        )
        cooldown = self.config.alerts.ticker_cooldown_days
        strikes = summary.first_finds(found.filter("struck"), cooldown)
        kinds = {
            "Every stock drilled": summary.once_a_month(graded),
            "Finalists": summary.first_finds(found, cooldown),
            "Rejected by the acid": summary.first_finds(found.filter("vetoed"), cooldown),
            "Survived the acid": summary.first_finds(found.filter(~pl.col("vetoed")), cooldown),
            "Strikes": strikes,
        }
        weeks = len(material.days)
        evidence = [c for c in graded.columns if "." in c]
        known = graded.select(pl.col(c).is_not_null().mean() for c in evidence).row(0, named=True)
        market = material.archive.market
        return Results(
            period=period,
            config=self.config.fingerprint(),
            commit=os.environ.get("GITHUB_SHA"),
            run=_public_run(),
            first=terms.first,
            last=terms.last,
            prices_to=date.fromordinal(market.ends),
            weeks=weeks,
            cost_bps_per_side=terms.cost_bps_per_side,
            companies=graded["cik"].n_unique(),
            drilled_a_week=round(graded.height / weeks, 1),
            linked=round(material.linked, 4),
            turned_away=summary.shares(turned_away, weeks),
            finalists=found.height,
            rejected={
                "vetoed": int(found["vetoed"].sum()),
                "short of the bar": int((~found["vetoed"] & ~found["struck"]).sum()),
                "struck": int(found["struck"].sum()),
            },
            groups=tuple(summary.group(name, finds, terms) for name, finds in kinds.items()),
            bands=summary.bands(graded, terms),
            strikes=self._finds(strikes),
            known={name: round(share, 3) for name, share in known.items()},
            benchmark=_by_year(market),
        )

    def _finds(self, strikes: pl.DataFrame) -> tuple[Find, ...]:
        """List every strike, noting which ones the limits on emails would have let through."""
        rules = self.config.backtest
        outbox = Outbox(self.config.alerts)
        out = []
        for row in strikes.sort(["day", "grade"], descending=[False, True]).to_dicts():
            now = datetime.combine(row["day"], time(22), UTC)
            label = f"{row['ticker']}-{row['day']}"
            letter = outbox.reserve(label, row["ticker"], row["day"], now)
            results = {
                days: (
                    round(summary.after_costs(row[f"own_{days}"], rules.cost_bps_per_side), 4),
                    round(row[f"market_{days}"], 4),
                )
                for days in rules.holding_days
                if row[f"own_{days}"] is not None
            }
            out.append(
                Find(
                    day=row["day"],
                    ticker=row["ticker"],
                    cik=row["cik"],
                    name=row["name"],
                    grade=row["grade"],
                    layers={name: row[name] for name in LAYER_NAMES},
                    alerted=isinstance(letter, Letter),
                    bought=row["bought"],
                    results=results,
                    stopped=tuple(d for d in rules.holding_days if row[f"stopped_{d}"]),
                )
            )
        return tuple(out)


def _last(table: pl.DataFrame, column: str = "day") -> date:
    last = table[column].max()
    if not isinstance(last, date):
        raise TypeError(f"no {column} in the table")
    return last


def _benchmark(closes: pl.DataFrame, ticker: str) -> Quotes:
    rows = closes.filter(pl.col("ticker") == ticker)
    main = rows.group_by("cusip").len().sort("len")["cusip"][-1]
    rows = rows.filter(pl.col("cusip") == main).sort("day")
    return Quotes(_ordinals(rows["day"]), rows["close"].to_numpy()).without_slips()


def _by_year(market: Market) -> dict[int, float]:
    years = range(date.fromordinal(int(market.benchmark.days[0])).year + 1,
                  date.fromordinal(market.ends).year + 1)  # fmt: skip
    return {
        year: round(
            market.change(date(year - 1, 12, 31).toordinal(), date(year, 12, 31).toordinal()), 3
        )
        for year in years
    }


def _ordinals(days: pl.Series) -> Days:
    since_1970 = days.cast(pl.Int32).to_numpy()
    return np.asarray(since_1970 + date(1970, 1, 1).toordinal(), dtype=np.int32)


def _jobs(
    chosen: pl.DataFrame, closes: pl.DataFrame, family: Mapping[str, tuple[str, ...]],
    trades: pl.DataFrame,
) -> list[Job]:  # fmt: skip
    """Give each company its own days, prices and insider trades, and nobody else's."""
    days, prices = _ordinals(closes["day"]), closes["close"].to_numpy()
    first_row = {
        cusip: (start, count)
        for cusip, start, count in closes.with_row_index()
        .group_by("cusip")
        .agg(pl.col("index").min(), pl.len())
        .iter_rows()
    }

    def quotes(relatives: tuple[str, ...]) -> Quotes:
        """The share's closes under every CUSIP it has had, each taking over from the one before."""
        parts = []
        for i, one in enumerate(relatives):
            start, count = first_row[one]
            mine = slice(start, start + count)
            if i + 1 < len(relatives):
                handover = days[first_row[relatives[i + 1]][0]]
                mine = slice(start, start + int(np.searchsorted(days[mine], handover)))
            parts.append(mine)
        return Quotes(
            np.concatenate([days[p] for p in parts]), np.concatenate([prices[p] for p in parts])
        )

    dealt = trades.partition_by("cik", as_dict=True, include_key=False)
    nothing = trades.drop("cik").clear()
    jobs = []
    for (cik,), rows in chosen.partition_by("cik", as_dict=True, maintain_order=True).items():
        lineages = [family[cusip] for cusip in rows["cusip"]]
        kinds = {lineage: i for i, lineage in enumerate(dict.fromkeys(lineages))}
        jobs.append(
            Job(
                cik=int(str(cik)),
                days=tuple(
                    (day, kinds[lineage])
                    for day, lineage in zip(rows["day"], lineages, strict=True)
                ),
                shares=tuple(quotes(lineage) for lineage in kinds),
                trades=dealt.get((cik,), nothing),
            )
        )
    return jobs
