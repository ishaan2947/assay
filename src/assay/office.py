"""The assay office: runs one session and enters the results in the permanent record.

The order matters. Strikes are logged before any alert is reserved, alerts are reserved before
anything is sent, and all of it is saved by the caller before an email can leave. Running the same
session twice changes nothing the second time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from assay import pipeline
from assay.alerts.words import headline
from assay.config import Config
from assay.data.desk import Desk
from assay.data.edgar import Edgar
from assay.data.http import ProviderError
from assay.data.prices import PriceProvider, SecPrices, sec
from assay.market_calendar import next_session, previous_session
from assay.ops import shadow
from assay.ops.ledger import Mark, PublicClose, Strike
from assay.ops.outbox import Letter
from assay.ops.state import State
from assay.record import Attempt, Finalist, Run, Trigger

log = logging.getLogger(__name__)

#: The SEC publishes a day's closing prices between two and six weeks later.
_CLOSES_DUE = range(10, 61)


@dataclass(frozen=True, slots=True)
class Outcome:
    """What a run amounted to, for the log and for the workflow around it."""

    session: date
    already_done: bool = False
    problems: tuple[str, ...] = ()
    review: shadow.Review | None = None
    went_live: bool = False

    @property
    def healthy(self) -> bool:
        return not self.problems


@dataclass(slots=True)
class Office:
    config: Config
    state: State
    edgar: Edgar
    desk: Desk
    prices: PriceProvider

    def work(
        self,
        session: date,
        trigger: Trigger,
        clock: Callable[[], datetime],
        *,
        again: bool = False,
    ) -> Outcome:
        """Assay one session, unless it has been done already."""
        state = self.state
        previous = state.runs.get(session)
        if previous and previous.healthy and not again:
            if trigger == "schedule" and not previous.healthy_on_schedule:
                self._record(session, trigger, clock(), previous, None)
                self._start_trial(session)
                state.save()
            log.info("%s has already been assayed", session)
            return Outcome(session, already_done=True)
        try:
            findings = pipeline.run(session, self.config, self.edgar, self.desk, self.prices)
        except Exception as error:
            log.exception("the run for %s failed", session)
            known = isinstance(error, ProviderError | RuntimeError)
            text = str(error) if known else f"Unexpected {type(error).__name__}"
            self._record(session, trigger, clock(), previous, None, (text,))
            state.save()
            return Outcome(session, problems=(text,))

        self._record(session, trigger, clock(), previous, findings, findings.problems)
        if trigger == "schedule":
            self._start_trial(session)
        if findings.problems:
            state.save()
            return Outcome(session, problems=findings.problems)

        self._log_strikes(findings, clock())
        self._grade_old_strikes(session)
        self._publish_closes(session)
        verdict = shadow.review(state.mode, state.runs, session, self.config.shadow)
        went_live = state.mode.live_since is None and verdict.passed
        if went_live:
            state.mode.live_since = next_session(session)
            log.info("the trial has been passed: alerts go live on %s", state.mode.live_since)
        state.save()
        return Outcome(session, review=verdict, went_live=went_live)

    def _start_trial(self, session: date) -> None:
        if self.state.mode.trial_since is None:
            self.state.mode.trial_since = session

    def _record(
        self, session: date, trigger: Trigger, now: datetime, previous: Run | None,
        findings: pipeline.Findings | None, problems: tuple[str, ...] = (),
    ) -> None:  # fmt: skip
        attempt = Attempt(at=now, trigger=trigger, healthy=not problems, problems=problems)
        attempts = (*(previous.attempts if previous else ()), attempt)
        if findings is None or problems:
            # Keep what an earlier healthy attempt found, and say what went wrong this time.
            base = previous or Run(
                session=session,
                attempts=attempts,
                mode=self.state.mode.on(session),
                config=self.config.fingerprint(),
            )
            changes: dict[str, object] = {"attempts": attempts}
            if findings and not base.healthy:
                changes |= {"counts": findings.counts, "coverage": findings.coverage}
            self.state.record_run(base.model_copy(update=changes))
            return
        finalists = []
        for new in findings.specimens:
            page = self.state.catalogue(new)
            finalists.append(
                Finalist(
                    ticker=new.ticker,
                    name=new.name,
                    grade=new.grade,
                    struck=new.struck,
                    specimen=page.id,
                )
            )
        self.state.record_run(
            Run(
                session=session,
                attempts=attempts,
                mode=self.state.mode.on(session),
                config=self.config.fingerprint(),
                counts=findings.counts,
                turned_away=findings.turned_away,
                coverage=findings.coverage,
                grades=findings.grades,
                finalists=tuple(finalists),
            )
        )

    def _log_strikes(self, findings: pipeline.Findings, now: datetime) -> None:
        """Enter strikes in the ledger, then reserve an alert for the best one still untold."""
        state, session = self.state, findings.session
        mode = state.mode.on(session)
        for s in findings.specimens:  # Highest grade first, so the best takes the free slot.
            if not s.struck:
                continue
            strike = state.ledger.record_strike(
                Strike(
                    id=s.id,
                    session=session,
                    ticker=s.ticker,
                    cik=s.cik,
                    name=s.name,
                    grade=s.grade,
                    mode=mode,
                    layers={layer.layer: layer.score for layer in s.layers},
                    reason=headline(s),
                ),
                self.config.alerts.ticker_cooldown_days,
            )
            if mode == "live":
                answer = state.outbox.reserve(strike.id, s.ticker, session, now)
                if isinstance(answer, Letter):
                    log.info("%s: alert reserved", s.ticker)
                else:
                    log.info("%s: alert held back, %s", s.ticker, answer.reason)

    def _grade_old_strikes(self, today: date) -> None:
        """Compare each strike with the benchmark, from the first close a reader could act on."""
        ledger, benchmark = self.state.ledger, self.config.ledger.benchmark
        digits = 4 if self.prices.publishable else 2  # Whole percent, so no price can be recovered.
        for strike, days, due in ledger.due_marks(today, self.config.ledger.grade_after_days):
            start = next_session(strike.session)
            end = previous_session(due + timedelta(days=1))
            found = self.prices.performance([strike.ticker, benchmark], start, end)
            if benchmark not in found or found[benchmark].last_session != end:
                log.warning("%s: no benchmark return to %s yet", strike.id, end)
                continue
            own = found.get(strike.ticker)
            if own is None:
                log.warning("%s: no prices since the strike", strike.id)
                continue
            stopped = own.last_session if (end - own.last_session).days > 7 else None
            ledger.record_mark(
                Mark(
                    strike_id=strike.id,
                    days=days,
                    measured_on=end,
                    stock_return=round(own.total_return, digits),
                    benchmark_return=round(found[benchmark].total_return, digits),
                    stopped_trading=stopped,
                )
            )

    def _publish_closes(self, today: date) -> None:
        """Fill in strike prices from the SEC's own files, which anybody is free to republish."""
        ledger = self.state.ledger
        known = {(c.strike_id, c.on) for c in ledger.closes()}
        books: dict[str, SecPrices | None] = {}
        for strike in ledger.strikes():
            for day in (strike.session, next_session(strike.session)):
                if (strike.id, day) in known or (today - day).days not in _CLOSES_DUE:
                    continue
                settled = next_session(day)
                name = sec.file_name(settled)
                if name not in books:
                    books[name] = self._read_closes(settled)
                book = books[name]
                price = book.closes([strike.ticker], day).get(strike.ticker) if book else None
                if price:
                    source = f"{sec.FILES_URL}/{name}.zip"
                    ledger.record_close(PublicClose(strike.id, strike.ticker, day, price, source))

    def _read_closes(self, settled: date) -> SecPrices | None:
        try:
            archive = sec.download(self.edgar.client, settled)
        except ProviderError as error:
            log.warning("%s", error)  # Only delays a public price, so never worth failing over.
            return None
        if archive is None:
            return None
        book = SecPrices()
        book.add(archive)
        return book
