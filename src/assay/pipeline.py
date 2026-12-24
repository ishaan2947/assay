"""One day's work: survey the market, drill what is liquid, then try to destroy what looks good.

This module reads data and returns findings. It keeps no state and sends nothing, which is why the
same day can be run twice without consequence.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import partial

from assay import acid
from assay.config import Config
from assay.core_sample.core import in_tenths
from assay.data.desk import Desk
from assay.data.edgar import Company, Edgar, Listing
from assay.data.facts import FactBook, Fundamentals
from assay.data.http import ProviderError, in_parallel
from assay.data.insiders import InsiderActivity, summarise
from assay.data.prices import PriceHistory, PriceProvider, RecentTrading
from assay.data.sectors import sector_of
from assay.record import AcidResult, Source, Specimen, layers_of
from assay.scoring import measure
from assay.scoring.grading import Grade, grade

log = logging.getLogger(__name__)

_HISTORY = timedelta(days=round(365.25 * 5) + 60)
_BAND = 5  # Grades are counted in bands of five points.


class NotReadyError(RuntimeError):
    """The data for this session is not there yet, or not good enough to judge by."""


@dataclass(frozen=True, slots=True)
class Prospect:
    """A listed company whose shares trade enough to be worth drilling."""

    cik: int
    ticker: str
    name: str
    trading: RecentTrading


@dataclass(frozen=True, slots=True)
class Sample:
    """A drilled company and everything measured about it."""

    prospect: Prospect
    sector: str
    fundamentals: Fundamentals
    history: PriceHistory
    valuation: measure.Valuation | None
    past: tuple[measure.Valuation | None, ...]
    drop: measure.Fall | None
    grade: Grade | None = None
    activity: InsiderActivity | None = None


@dataclass(frozen=True, slots=True)
class Findings:
    """Everything a run learned."""

    session: date
    counts: dict[str, int]
    turned_away: dict[str, int]
    coverage: dict[str, float]
    grades: tuple[int, ...]
    specimens: tuple[Specimen, ...]  # Highest grade first.
    problems: tuple[str, ...]


def survey(
    listings: Iterable[Listing],
    recent: Mapping[str, RecentTrading],
    config: Config,
) -> tuple[list[Prospect], Counter[str]]:
    """Pick each company's most traded share class, then turn away penny and illiquid stocks."""
    best: dict[int, Prospect] = {}
    companies = set()
    for listing in listings:
        companies.add(listing.cik)
        trading = recent.get(listing.ticker)
        rival = best.get(listing.cik)
        if trading is None or (
            rival and rival.trading.median_dollar_volume >= trading.median_dollar_volume
        ):
            continue
        best[listing.cik] = Prospect(listing.cik, listing.ticker, listing.name, trading)
    rules = config.survey
    prospects = []
    turned_away = Counter({"untraded": len(companies) - len(best)})
    for prospect in best.values():
        if prospect.trading.price < rules.min_price_usd:
            turned_away["penny"] += 1
        elif prospect.trading.median_dollar_volume < rules.min_median_dollar_volume:
            turned_away["illiquid"] += 1
        else:
            prospects.append(prospect)
    return sorted(prospects, key=lambda p: p.cik), turned_away


def examine(
    book: FactBook, history: PriceHistory, day: date, min_sessions: int
) -> tuple[Fundamentals, measure.Valuation | None, tuple[measure.Valuation | None, ...],
           measure.Fall | None] | None:  # fmt: skip
    """The slow part of drilling: replay a company's filings against its price history."""
    timeline = list(book.timeline(until=day, since=day - _HISTORY))
    if not timeline or book.last_report is None:
        return None
    f = timeline[-1]
    return (
        f,
        measure.valuation(f, history, day),
        tuple(measure.own_history(timeline, history, day)),
        measure.fall(history, day, min_sessions),
    )


def _examine_all[K, T](
    work: Callable[[tuple[K, FactBook, PriceHistory]], tuple[K, T]],
    jobs: Iterable[tuple[K, FactBook, PriceHistory]],
    expected: int,
) -> list[tuple[K, T]]:
    """Spread the slow part over every processor when there is enough of it to be worth it."""
    if expected < 200:
        return [work(job) for job in jobs]
    fresh = multiprocessing.get_context("spawn")  # Forking a process with threads can freeze it.
    with ProcessPoolExecutor(max_workers=os.cpu_count(), mp_context=fresh) as pool:
        return list(pool.map(work, jobs, chunksize=16))


def _examine_job(
    day: date, min_sessions: int, job: tuple[int, FactBook, PriceHistory]
) -> tuple[int, object]:
    cik, book, history = job
    return cik, examine(book, history, day, min_sessions)


def market_value(f: Fundamentals, history: PriceHistory, price: float) -> float | None:
    """A rough size for the survey's gate only. Valuation insists on a more careful share count."""
    if f.shares is not None and f.shares_on is not None:
        issued = f.shares * history.factor_on(f.shares_on)
    elif f.diluted_shares is not None:
        issued = f.diluted_shares * history.factor_on(f.reported_on)
    else:
        return None
    return issued * price


def drill(
    prospects: Sequence[Prospect], desk: Desk, prices: PriceProvider, session: date, config: Config
) -> tuple[list[Sample], Counter[str], float]:
    """Open up every prospect. Returns the samples, who was turned away, and facts coverage."""
    turned_away: Counter[str] = Counter()
    codes = desk.sic_codes(p.cik for p in prospects)
    drillable = []
    for prospect in prospects:
        if prospect.cik in codes and config.survey.excludes_sic(codes[prospect.cik]):
            turned_away["financial"] += 1
        else:
            drillable.append(prospect)
    known = [p for p in drillable if p.cik in codes]
    failed = desk.refresh([p.cik for p in known], session)
    readable = [p for p in known if p.cik not in failed]
    coverage = len(readable) / len(drillable) if drillable else 0.0
    turned_away["unreadable"] += len(drillable) - len(readable)

    log.info("fetching five years of prices for %d stocks", len(readable))
    histories = prices.histories([p.ticker for p in readable], session)
    by_cik = {p.cik: p for p in readable if p.ticker in histories}
    turned_away["unseasoned"] += len(readable) - len(by_cik)

    def jobs() -> Iterable[tuple[int, FactBook, PriceHistory]]:
        for cik, prospect in by_cik.items():
            yield cik, desk.book(cik) or FactBook(cik, "", {}), histories[prospect.ticker]

    minimum = config.survey.min_price_history_sessions
    log.info("drilling %d stocks", len(by_cik))
    samples = []
    for cik, result in _examine_all(partial(_examine_job, session, minimum), jobs(), len(by_cik)):
        prospect = by_cik[cik]
        history = histories[prospect.ticker]
        if not isinstance(result, tuple):
            turned_away["unreported"] += 1
            continue
        f, now, past, drop = result
        size = market_value(f, history, prospect.trading.price)
        if drop is None:
            turned_away["unseasoned"] += 1
        elif size is None or size < config.survey.min_market_cap_usd:
            turned_away["small"] += 1
        else:
            sector = sector_of(codes[cik])
            samples.append(Sample(prospect, sector, f, history, now, past, drop))
    return samples, turned_away, coverage


def _peers(samples: Iterable[Sample]) -> dict[str, measure.Peers]:
    groups: dict[str, list[Sample]] = defaultdict(list)
    for s in samples:
        groups[s.sector].append(s)
    return {
        sector: measure.Peers(
            ebit_yields=tuple(s.valuation.ebit_yield if s.valuation else None for s in group),
            fcf_yields=tuple(s.valuation.fcf_yield if s.valuation else None for s in group),
            falls=tuple(s.drop.depth if s.drop else None for s in group),
        )
        for sector, group in groups.items()
    }


def _graded(s: Sample, peers: Mapping[str, measure.Peers], config: Config) -> Sample:
    measured = measure.everything(
        s.fundamentals, s.valuation, s.past, s.drop, s.activity, peers[s.sector]
    )
    return replace(s, grade=grade(config, measured))


def could_be_finalist(s: Sample, config: Config) -> bool:
    """Whether a perfect insider score would be enough to make this stock a finalist.

    Reading tens of thousands of insider filings a night is wasteful when, for most stocks, no
    amount of insider buying could matter. This bound skips those without changing any result.
    """
    if s.grade is None:
        return False
    best_total = s.grade.total + config.composite.weights["conviction"]
    best_strong = len(s.grade.strong_layers) + 1
    rules = config.finalists
    return best_total >= rules.min_grade and best_strong >= rules.min_strong_layers


def is_finalist(s: Sample, config: Config) -> bool:
    rules = config.finalists
    return (
        s.grade is not None
        and s.grade.total >= rules.min_grade
        and len(s.grade.strong_layers) >= rules.min_strong_layers
    )


def judge(
    result: Grade, reactions: Sequence[acid.Reaction], f: Fundamentals, current: bool, day: date,
    config: Config,
) -> tuple[str, ...]:  # fmt: skip
    """Every reason this stock is not a strike, most serious first. An empty answer is a strike."""
    rules = config.strike
    reasons = [r.finding for r in reactions if r.verdict == "veto"]
    if result.total < rules.min_grade:
        reasons.append(f"Grade {in_tenths(result.total)} is short of the {rules.min_grade:g} bar")
    strong = [result[name] for name in result.strong_layers]
    if len(strong) < rules.min_strong_layers:
        reasons.append(f"{len(strong)} strong layers, and {rules.min_strong_layers} are needed")
    elif sum(x.coverage >= rules.min_evidence_coverage for x in strong) < rules.min_strong_layers:
        reasons.append("Too much evidence is missing from its strong layers")
    reasons += [f"{r.finding} ({_plain(r.test)})" for r in reactions if r.verdict == "unknown"]
    age = (day - f.period_end).days
    if age > rules.max_fundamentals_age_days:
        reasons.append(f"Its latest accounts are {age} days old")
    if not current:
        reasons.append("Its newest report has not reached the SEC's data feed yet")
    return tuple(reasons)


def _plain(test: str) -> str:
    return f"{test.replace('_', ' ')} test"


def _sources(company: Company, activity: InsiderActivity | None, day: date) -> tuple[Source, ...]:
    out = []
    seen = set()
    for forms, label in ((("10-K", "10-KT"), "Annual report"), (("10-Q",), "Quarterly report")):
        filing = company.latest(*forms, by=day)
        if filing:
            out.append(Source(label=label, filed=filing.filed, url=filing.url))
            seen.add(filing.accession)
    bought = set(activity.accessions if activity else ())
    out += [
        Source(label="Insider purchase", filed=f.filed, url=f.url)
        for f in company.filings
        if f.accession in bought and f.accession not in seen
    ][:12]
    return tuple(out)


def acid_test(
    s: Sample, company: Company, current: bool, desk: Desk, day: date, config: Config
) -> Specimen:
    """Pour the acids on one finalist and write up what is left."""
    if s.grade is None or s.drop is None:
        raise ValueError(f"{s.prospect.ticker} has not been graded")
    f = s.fundamentals
    reactions = acid.run(
        acid.Sample(day, f, s.valuation, s.history, company, desk.text), config.acid
    )
    reasons = judge(s.grade, reactions, f, current, day, config)
    return Specimen(
        id=f"{s.prospect.ticker}-{day.isoformat()}",
        session=day,
        ticker=s.prospect.ticker,
        name=company.name or s.prospect.name,
        cik=s.prospect.cik,
        sector=s.sector,
        grade=s.grade.total,
        struck=not reasons,
        reasons=reasons,
        layers=layers_of(s.grade, config),
        acid=tuple(AcidResult.of(r) for r in reactions),
        fall_from_high=round(s.drop.depth, 2),
        business_decline=round(measure.business_decline(f), 2),
        insiders_bought=round(s.activity.bought) if s.activity else 0.0,
        accounts_to=f.period_end,
        sources=_sources(company, s.activity, day),
        config=config.fingerprint(),
    )


def _health(counts: Mapping[str, int], coverage: Mapping[str, float], config: Config) -> list[str]:
    rules = config.health
    problems = []
    if counts["drilled"] < rules.min_universe:
        problems.append(
            f"Only {counts['drilled']:,} stocks could be drilled, "
            f"and a survey needs {rules.min_universe:,}."
        )
    needed = {
        "prices": rules.min_price_coverage,
        "accounts": rules.min_fundamentals_coverage,
        "insider filings": rules.min_insider_coverage,
    }
    problems += [
        f"Only {coverage[name]:.1%} of {name} arrived, and {least:.0%} is needed."
        for name, least in needed.items()
        if coverage[name] < least
    ]
    return problems


def run(session: date, config: Config, edgar: Edgar, desk: Desk, prices: PriceProvider) -> Findings:
    """The whole day, from every listed company down to the strikes."""
    listings = edgar.listings()
    benchmark = config.ledger.benchmark
    log.info("surveying %d listings for %s", len(listings), session)
    recent = prices.recent([*(x.ticker for x in listings), benchmark], session)
    if benchmark not in recent or recent[benchmark].last_session != session:
        raise NotReadyError(
            f"{prices.name} has no {benchmark} close for {session} yet. If the exchange was shut "
            "without notice, add the date to UNSCHEDULED_CLOSURES in market_calendar.py."
        )
    prospects, turned_away = survey(listings, recent, config)
    fresh = [p for p in prospects if p.trading.last_session == session]
    price_coverage = len(fresh) / len(prospects) if prospects else 0.0
    turned_away["untraded"] += len(prospects) - len(fresh)

    samples, more, fact_coverage = drill(fresh, desk, prices, session, config)
    turned_away += more
    peers = _peers(samples)
    samples = [_graded(s, peers, config) for s in samples]

    candidates = [s for s in samples if could_be_finalist(s, config)]
    log.info("reading insider filings for %d candidates", len(candidates))
    window = config.layers["conviction"].window_days or 90
    current: dict[int, bool] = {}

    def look_closer(s: Sample) -> Sample | None:
        """Check a candidate against its live filing list and add what its insiders did."""
        cik = s.prospect.cik
        try:
            company = desk.company(cik)
            before = desk.book(cik)
            current[cik] = desk.is_current(company, session)
            book = desk.book(cik)
            trades = desk.trades(company, session, window)
        except ProviderError as error:
            log.warning("%s: %s", s.prospect.ticker, error)
            return None
        if book and book != before:  # It reported after the last index came out.
            result = examine(book, s.history, session, config.survey.min_price_history_sessions)
            if result:
                f, now, past, drop = result
                s = replace(s, fundamentals=f, valuation=now, past=past, drop=drop)
        activity = None if trades is None else summarise(trades, session, window)
        return _graded(replace(s, activity=activity), peers, config)

    closer = {s.prospect.cik: s for s in in_parallel(look_closer, candidates) if s}
    samples = [closer.get(s.prospect.cik, s) for s in samples]
    finalists = sorted(
        (s for s in closer.values() if is_finalist(s, config)),
        key=lambda s: (-(s.grade.total if s.grade else 0), s.prospect.ticker),
    )[: config.finalists.max_per_day]

    log.info("acid testing %d finalists", len(finalists))
    specimens = tuple(
        acid_test(s, desk.company(s.prospect.cik), current[s.prospect.cik], desk, session, config)
        for s in finalists
    )
    bands = Counter(min(int(s.grade.total) // _BAND, 19) for s in samples if s.grade)
    counts = {
        "listed": len({x.cik for x in listings}),
        "scanned": len({x.cik for x in listings}) - turned_away["untraded"],
        "drilled": len(samples),
        "checked_for_insiders": len(candidates),
        "acid_tested": len(specimens),
        "struck": sum(x.struck for x in specimens),
    }
    forms = desk.forms_read / desk.forms_needed if desk.forms_needed else 1.0
    checked = len(closer) / len(candidates) if candidates else 1.0
    coverage = {
        "prices": round(price_coverage, 4),
        "accounts": round(fact_coverage, 4),
        "insider filings": round(min(forms, checked), 4),
    }
    return Findings(
        session=session,
        counts=counts,
        turned_away={k: n for k, n in sorted(turned_away.items()) if n},
        coverage=coverage,
        grades=tuple(bands.get(i, 0) for i in range(100 // _BAND)),
        specimens=specimens,
        problems=tuple(_health(counts, coverage, config)),
    )
