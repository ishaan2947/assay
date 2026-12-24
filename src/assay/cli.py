"""The command line. The nightly workflow and your own terminal both come through here."""

from __future__ import annotations

import argparse
import logging
import os
import shlex
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl
import polars.selectors as cs

from assay import config
from assay.alerts.email import compose
from assay.alerts.polish import Claude, Editor
from assay.alerts.post import send_waiting
from assay.alerts.providers import (
    RESEND_SENDER,
    DeliveryError,
    EmailProvider,
    Outfolder,
    Resend,
    Smtp,
)
from assay.config import Config
from assay.data.desk import Desk
from assay.data.edgar import Edgar, MissingContactError
from assay.data.http import ProviderError
from assay.data.prices import RecentTrading
from assay.data.prices.alpaca import AlpacaPrices
from assay.demo import STORY_ENDS, DemoMarket
from assay.market_calendar import latest_completed_session
from assay.office import Office, Outcome
from assay.ops.ledger import LedgerError
from assay.ops.state import State
from assay.phrasing import day_text
from assay.record import Run, Specimen
from assay.research import report
from assay.research.study import Study, StudyError, check_order
from assay.site.build import Edition, Site
from assay.site.views import trials

Work = Callable[[argparse.Namespace], int]

RESEARCH = Path("research")
#: Closing prices are final, and past the free feed's 15-minute delay, by this long after the bell.
_SETTLE_MINUTES = 30


class SetupError(RuntimeError):
    """Something only the owner can supply is missing."""


def _secret(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SetupError(f"{name} is not set. The setup steps in the README say where to get it")
    return value


def _now() -> datetime:
    return datetime.now(UTC)


# Talking to GitHub Actions. Outside a workflow these do nothing.


def _output(values: Mapping[str, object]) -> None:
    """Hand results to the steps and jobs that follow."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        edge = uuid.uuid4().hex  # Unguessable, so no text can end its own value early.
        text = "".join(f"{key}<<{edge}\n{value}\n{edge}\n" for key, value in values.items())
        with Path(path).open("a", encoding="utf-8") as out:
            out.write(text)


def _summary(lines: Sequence[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with Path(path).open("a", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")


# Choosing providers


def _prices(rules: Config) -> AlpacaPrices:
    return AlpacaPrices(
        _secret("ALPACA_KEY_ID"),
        _secret("ALPACA_SECRET_KEY"),
        liquidity_window=rules.survey.liquidity_window,
    )


def _mailer() -> EmailProvider:
    """Resend by default. Any ordinary mail server takes over if SMTP_HOST is set."""
    host = os.environ.get("SMTP_HOST")
    if host:
        user = _secret("SMTP_USER")
        return Smtp(
            host,
            int(os.environ.get("SMTP_PORT") or 587),
            user,
            _secret("SMTP_PASSWORD"),
            os.environ.get("ALERT_FROM") or user,
        )
    sender = os.environ.get("ALERT_FROM") or RESEND_SENDER
    return Resend(_secret("RESEND_API_KEY"), sender=sender)


def _editor() -> Editor | None:
    """Nobody, unless the owner has set a key, because this is the one step that is not free."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    return Claude(key) if key else None


class _BrokenPrices(AlpacaPrices):
    """Fails like a real outage, to prove that failures get reported."""

    def __init__(self) -> None:
        super().__init__("none", "none")

    def recent(self, tickers: Iterable[str], session: date) -> dict[str, RecentTrading]:  # noqa: ARG002
        raise ProviderError("alpaca", "this outage was simulated by request")


# Commands


def run(args: argparse.Namespace) -> int:
    rules = config.load()
    session = args.session or latest_completed_session(_now(), _SETTLE_MINUTES)
    if args.simulate_failure:
        return _simulate_failure(rules, session)
    state = State(args.state, rules)
    edgar = Edgar(_secret("SEC_CONTACT_EMAIL"))
    office = Office(rules, state, edgar, Desk(edgar, args.cache / "desk"), _prices(rules))
    outcome = office.work(
        session, "schedule" if args.scheduled else "manual", _now, again=args.again
    )
    _announce(outcome, state)
    return 0 if outcome.healthy else 1


def _simulate_failure(rules: Config, session: date) -> int:
    """Take the real path to a real failure, on a scratch record that is thrown away after."""
    market = DemoMarket(ordinary=0)
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        state = State(folder / "state", rules)
        office = Office(rules, state, market.edgar(), market.desk(folder), _BrokenPrices())
        _announce(office.work(session, "manual", _now), state)
    return 1


def _announce(outcome: Outcome, state: State) -> None:
    """Say what happened, to a person and to the rest of the workflow."""
    day, waiting = day_text(outcome.session), len(state.outbox.waiting)
    trial = outcome.review.problems if outcome.review and not state.mode.live_since else ()
    live = state.mode.live_since if outcome.went_live else None
    _output(
        {
            "day": day,
            "worked": "false" if outcome.already_done else "true",
            "problems": "\n".join(outcome.problems),
            "alerts": waiting,
            "trial_problems": "\n".join(trial),
            "went_live": day_text(live) if live else "",
        }
    )
    if outcome.already_done:
        lines = [f"{day} had already been assayed, so there was nothing to do."]
    elif outcome.problems:
        lines = [f"The survey for {day} failed.", "", *(f"- {p}" for p in outcome.problems)]
    else:
        lines = _account(day, state.runs[outcome.session])
    if waiting:
        lines += ["", f"Alerts waiting to be sent: {waiting}."]
    print("\n".join(lines))
    _summary(["## Survey", "", *lines])


def _account(day: str, done: Run) -> list[str]:
    counts = done.counts
    return [
        f"{day}: {counts['scanned']:,} scanned, {counts['drilled']:,} drilled, "
        f"{counts['acid_tested']} acid tested, {counts['struck']} struck.",
        "Arrived: " + ", ".join(f"{share:.1%} of {name}" for name, share in done.coverage.items()),
        "",
        *(f"- {f.ticker}: {f.grade:.1f}{', a strike' if f.struck else ''}" for f in done.finalists),
    ]


def send(args: argparse.Namespace) -> int:
    rules = config.load()
    state = State(args.state, rules)
    if not state.outbox.waiting:
        print("There is nothing to send.")
        return 0

    def checkpoint() -> None:
        """Store the intent to send somewhere safe before acting on it."""
        if args.checkpoint:
            subprocess.run(shlex.split(args.checkpoint), check=True)  # noqa: S603 - ours

    sent = send_waiting(
        state, rules, _prices(rules), _mailer(), _secret("ALERT_EMAIL"),
        Edition.from_environment().url, _now, checkpoint, _editor(),
    )  # fmt: skip
    print(f"Alerts accepted for delivery: {sent}.")
    _summary(["## Alerts", "", f"Accepted for delivery: {sent}."])
    return 0


def _demo_rules() -> Config:
    """The real thresholds. Only the size of the market differs, because the demo's is small."""
    rules = config.load()
    return rules.model_copy(update={"health": rules.health.model_copy(update={"min_universe": 20})})


def _demo_strike(folder: Path, market: DemoMarket) -> tuple[State, Specimen]:
    """Work the invented market's one interesting day."""
    rules = _demo_rules()
    state = State(folder / "state", rules)
    office = Office(rules, state, market.edgar(), market.desk(folder / "cache"), market.prices())
    night = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)
    outcome = office.work(STORY_ENDS, "schedule", lambda: night)
    if not outcome.healthy:
        raise RuntimeError(f"the demonstration failed: {' '.join(outcome.problems)}")
    return state, next(s for s in state.specimens.values() if s.struck)


def _build_demo(out: Path, edition: Edition) -> None:
    market = DemoMarket()
    with tempfile.TemporaryDirectory() as folder:
        state, struck = _demo_strike(Path(folder), market)
        night = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)
        demo = replace(edition, url=f"{edition.url}demo/", demo=True)
        Site(state, _demo_rules(), demo, night).build(out)
        email = compose(
            struck, price=market.close(struck.ticker, STORY_ENDS), on=STORY_ENDS,
            config=_demo_rules(), site=demo.url, key="index", test=True,
        )  # fmt: skip
        Outfolder(out / "email").send(email, "you@example.com")


def site(args: argparse.Namespace) -> int:
    rules, edition = config.load(), Edition.from_environment()
    past = trials(args.research, rules)
    Site(State(args.state, rules), rules, edition, _now(), past).build(args.out)
    _build_demo(args.out / "demo", edition)
    print(f"The site is in {args.out}.")
    return 0


def demo(args: argparse.Namespace) -> int:
    _build_demo(args.out, Edition.from_environment())
    print(
        f"An invented market, surveyed: open {args.out / 'index.html'}\n"
        f"The email it would have sent: {args.out / 'email' / 'index.html'}"
    )
    return 0


def test_email(args: argparse.Namespace) -> int:
    """Send one email about an invented company, clearly marked TEST."""
    provider: EmailProvider = Outfolder(args.folder) if args.folder else _mailer()
    to = "you@example.com" if args.folder else _secret("ALERT_EMAIL")
    market = DemoMarket(ordinary=20)
    with tempfile.TemporaryDirectory() as folder:
        _, struck = _demo_strike(Path(folder), market)
    email = compose(
        struck, price=market.close(struck.ticker, STORY_ENDS), on=STORY_ENDS,
        config=_demo_rules(), site=f"{Edition.from_environment().url}demo/",
        key=f"test-{os.environ.get('GITHUB_RUN_ID') or uuid.uuid4().hex}", test=True,
        editor=_editor(),
    )  # fmt: skip
    receipt = provider.send(email, to)
    print(f"{provider.name} accepted the test email: {receipt}")
    _summary(["## Test email", "", f"{provider.name} accepted it. Receipt: `{receipt}`"])
    return 0


def verify(args: argparse.Namespace) -> int:
    """Check the whole public record, including the chain that protects the ledger."""
    state = State(args.state, config.load())
    ledger, letters, since = state.ledger, state.outbox.letters, state.mode.live_since
    healthy = sum(r.healthy for r in state.runs.values())
    print(
        f"Ledger: {len(ledger.entries)} entries, chain intact, head {ledger.head[:16]}\n"
        f"Sessions: {len(state.runs)}, of which {healthy} healthy\n"
        f"Specimens: {len(state.specimens)}\n"
        f"Alerts: {len(letters)}, of which {len(state.outbox.waiting)} waiting\n"
        f"Mode: {f'live since {day_text(since)}' if since else 'shadow'}"
    )
    return 0


def backtest(args: argparse.Namespace) -> int:
    """Replay past years from the SEC's public files. It needs no price feed."""
    rules = config.load()
    check_order(args.period, args.out, rules)
    study = Study(Edgar(_secret("SEC_CONTACT_EMAIL")), args.folder, rules)
    results, found = study.run(args.period)
    results.save(args.out / f"{args.period}.json")
    found.select(pl.exclude("which", "sector", "valued", r"^.*\..*$")).with_columns(
        cs.float().round(4)
    ).write_csv(args.out / f"{args.period}-finalists.csv")
    lines = [
        f"## The {args.period} period", "", report.markdown(results), "",
        "### What it could see", "", report.quality(results),
    ]  # fmt: skip
    print("\n".join(lines))
    _summary(lines)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="assay", description="Drills the US stock market for leads worth researching."
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    def command(work: Work, name: str, words: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=words, description=words)
        sub.set_defaults(work=work)
        return sub

    def with_state(sub: argparse.ArgumentParser) -> argparse.ArgumentParser:
        sub.add_argument("--state", type=Path, default=Path("state"), help="the record's folder")
        return sub

    sub = with_state(command(run, "run", "Survey the latest finished session."))
    sub.add_argument("--session", type=date.fromisoformat, help="a past session, as YYYY-MM-DD")
    sub.add_argument("--cache", type=Path, default=Path(".cache"))
    sub.add_argument("--scheduled", action="store_true", help="count this towards the shadow trial")
    sub.add_argument("--again", action="store_true", help="work a session that is already done")
    sub.add_argument("--simulate-failure", action="store_true", help="fail on purpose")

    sub = with_state(command(send, "send", "Send any alerts that are waiting."))
    sub.add_argument("--checkpoint", help="a command that saves the record, run before each email")

    sub = with_state(command(site, "site", "Build the website from the record."))
    sub.add_argument("--out", type=Path, default=Path("_site"))
    sub.add_argument("--research", type=Path, default=RESEARCH, help="the backtest's results")

    sub = command(demo, "demo", "Try everything on an invented market, with no keys.")
    sub.add_argument("--out", type=Path, default=Path("demo-site"))

    sub = command(test_email, "test-email", "Send one email clearly marked TEST.")
    sub.add_argument("--folder", type=Path, help="write it here instead of sending it")

    sub = command(backtest, "backtest", "Replay past years with today's rules.")
    sub.add_argument("period", choices=("development", "held-out"))
    sub.add_argument("--out", type=Path, default=RESEARCH, help="where results are kept")
    sub.add_argument("--folder", type=Path, default=Path(".archives"), help="for downloads (6 GB)")

    with_state(command(verify, "verify", "Check that the record is intact."))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        return int(args.work(args))
    except (
        SetupError,
        MissingContactError,
        ProviderError,
        DeliveryError,
        LedgerError,
        StudyError,
    ) as error:
        _output({"problems": str(error)})
        _summary([f"**Failed.** {error}"])
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
