"""The public website: complete, honest, self-contained, and free of anything private."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pytest

from assay import pipeline
from assay.config import Config
from assay.demo import STORY_ENDS, DemoMarket
from assay.market_calendar import next_session, sessions_between
from assay.office import Office
from assay.ops.ledger import Mark, PublicClose, Strike
from assay.ops.state import State
from assay.record import Attempt, Run
from assay.site.build import Edition, Site
from assay.site.views import trials
from tests.fixtures.results import made_up

EDITION = Edition("https://someone.example/assay/", "https://github.com/someone/assay")
NIGHT = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)  # 11 pm in New York on STORY_ENDS.


class Page(HTMLParser):
    """Just enough of a browser to check a page's structure."""

    _INLINE = frozenset({"a", "span", "strong", "small", "code"})

    def __init__(self, text: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.words: list[str] = []
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))
        self._break(tag)

    def handle_endtag(self, tag: str) -> None:
        self._break(tag)

    def _break(self, tag: str) -> None:
        """Anything but inline text starts on a line of its own."""
        if tag not in self._INLINE:
            self.words.append(" ")

    def handle_data(self, data: str) -> None:
        self.words.append(data)

    @property
    def text(self) -> str:
        return " ".join("".join(self.words).split())

    def all(self, tag: str) -> list[dict[str, str | None]]:
        return [attrs for name, attrs in self.tags if name == tag]


def read(folder: Path, path: str = "index.html") -> Page:
    return Page((folder / path).read_text("utf-8"))


Build = Callable[..., Path]


@pytest.fixture(scope="module")
def state(
    assay_day: pipeline.Findings, config: Config, tmp_path_factory: pytest.TempPathFactory
) -> State:
    """The demo market's one session, worked by the real office."""
    folder = tmp_path_factory.mktemp("site-state")
    market = DemoMarket(ordinary=0)
    state = State(folder, config)
    office = Office(config, state, market.edgar(), market.desk(folder / "desk"), market.prices())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pipeline, "run", lambda *_: assay_day)
        office.work(STORY_ENDS, "schedule", lambda: NIGHT)
    return state


@pytest.fixture(scope="module")
def site(state: State, config: Config, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("site")
    Site(state, config, EDITION, NIGHT).build(out)
    return out


@pytest.fixture
def build(config: Config, tmp_path: Path) -> Build:
    def make(state: State, now: datetime = NIGHT, edition: Edition = EDITION) -> Path:
        out = tmp_path / f"site-{len(list(tmp_path.iterdir()))}"
        Site(state, config, edition, now).build(out)
        return out

    return make


@pytest.fixture
def quiet(config: Config, tmp_path: Path) -> State:
    """Three healthy sessions in which nothing was worth even acid testing."""
    state = State(tmp_path / "quiet", config)
    for day in sessions_between(date(2027, 1, 4), date(2027, 1, 6)):
        state.runs[day] = quiet_run(day)
    return state


def quiet_run(day: date, *problems: str) -> Run:
    at = datetime(day.year, day.month, day.day, 4, tzinfo=UTC) + timedelta(days=1)
    return Run(
        session=day,
        attempts=(Attempt(at=at, trigger="schedule", healthy=not problems, problems=problems),),
        mode="shadow",
        config="x",
        counts={"listed": 5400, "scanned": 5188, "drilled": 1873, "checked_for_insiders": 9,
                "acid_tested": 0, "struck": 0},
        turned_away={"penny": 1240, "illiquid": 2075},
        grades=(100, 900, 800, 73, *[0] * 16),
    )  # fmt: skip


def pages(site: Path) -> Iterator[tuple[str, Page]]:
    for path in sorted(site.rglob("*.html")):
        name = path.relative_to(site).as_posix()
        yield name, read(site, name)


def test_every_link_and_picture_leads_somewhere(site: Path) -> None:
    checked = 0
    for name, page in pages(site):
        here = EDITION.url + name.removesuffix("index.html")
        for tag, attrs in page.tags:
            for key in ("href", "src", "srcset"):
                target = attrs.get(key)
                if not target or target.startswith("#"):
                    continue
                url = urljoin(here, target)
                if not url.startswith(EDITION.url):
                    assert tag in ("a", "link"), f"{name} loads {url} from another site"
                    continue
                path = site / urlsplit(url).path.removeprefix(EDITION.path)
                assert (path / "index.html" if path.is_dir() else path).is_file(), (name, target)
                checked += 1
    assert checked > 200


def test_every_page_is_well_formed_for_everyone(site: Path) -> None:
    for name, page in pages(site):
        assert len(page.all("h1")) == 1, name
        assert page.all("html")[0]["lang"] == "en"
        assert all("alt" in image for image in page.all("img")), name
        assert all(image.get("width") and image.get("height") for image in page.all("img")), name
        # The security policy blocks both, so either would silently do nothing.
        assert not any("style" in attrs for _, attrs in page.tags), name
        assert all(script.get("src") for script in page.all("script")), name


def test_the_same_record_gives_the_same_site(site: Path, state: State, build: Build) -> None:
    again = build(state)
    files = [p.relative_to(site) for p in site.rglob("*") if p.is_file()]
    assert len(files) > 40
    assert all((site / f).read_bytes() == (again / f).read_bytes() for f in files)


def test_no_licensed_price_is_published_anywhere(site: Path, state: State) -> None:
    market = DemoMarket()
    prices = {f"{market.close(s.ticker, STORY_ENDS):.2f}" for s in state.specimens.values()}
    assert len(prices) > 5
    for path in site.rglob("*"):
        if path.suffix in (".html", ".json", ".jsonl"):
            found = set(re.findall(r"\d+\.\d\d\b", path.read_text("utf-8")))
            assert not found & prices, path.name


def test_the_front_page_shows_the_survey(site: Path, assay_day: pipeline.Findings) -> None:
    page = read(site)
    for word in ("scanned", "drilled", "acid tested", "struck"):
        count = assay_day.counts[word.replace(" ", "_")]
        assert f"{word} {count:,}" in page.text
    assert "One strike" in page.text
    assert "Shadow mode until 12 Jan 2027 at the earliest" in page.text
    assert "Last successful run: 28 Dec 2026, 11:00 pm in New York" in page.text


def test_every_finalist_has_a_page_that_says_why(site: Path, state: State) -> None:
    library = read(site, "library/index.html").text
    for s in state.specimens.values():
        page = read(site, f"specimens/{s.id}/index.html").text
        assert s.name in library
        if s.struck:
            assert "A strike, at" in page
            continue
        assert "Turned down, at" in page
        assert all(reason in page for reason in s.reasons)
        assert s.reasons[0] in library


def test_silence_is_counted_in_new_york_days(quiet: State, build: Build) -> None:
    # Opened Monday 4 January, so late on Thursday evening is the fourth quiet day...
    thursday = datetime(2027, 1, 8, 4, 30, tzinfo=UTC)
    page = read(build(quiet, now=thursday))
    assert "4 days of silence" in page.text
    # ...and the page can carry on counting by itself.
    assert page.all("span")[0]["data-silence-from"] == "2027-01-03"
    assert "Nothing was worth acid testing" in page.text


def test_silence_starts_again_after_a_strike(quiet: State, build: Build) -> None:
    quiet.ledger.record_strike(strike("DEMOA", date(2027, 1, 5)), 90)
    page = read(build(quiet, now=datetime(2027, 1, 7, 4, tzinfo=UTC)))
    assert "1 day of silence" in page.text


def strike(ticker: str, day: date, mode: str = "shadow") -> Strike:
    return Strike(
        id=f"{ticker}-{day}", session=day, ticker=ticker, cik=1, name=f"{ticker} Demo Company",
        grade=80.0, mode=mode, layers={}, reason="cheap business",  # type: ignore[arg-type]
    )  # fmt: skip


def test_a_failed_run_is_admitted_beside_the_last_good_one(quiet: State, build: Build) -> None:
    bad = date(2027, 1, 7)
    quiet.runs[bad] = quiet_run(bad, "Alpaca has no SPY close.")
    page = read(build(quiet)).text
    assert "The run for 7 Jan 2027 did not finish: Alpaca has no SPY close." in page
    assert "On Wednesday 6 January 2027, nothing was." in page


def test_the_ledger_shows_losers_prices_and_what_is_still_to_come(
    quiet: State, build: Build
) -> None:
    day = date(2026, 7, 1)
    quiet.ledger.record_strike(strike("DEMOL", day), 90)
    quiet.ledger.record_mark(Mark(f"DEMOL-{day}", 30, date(2026, 7, 31), -0.42, 0.03))
    url = "https://www.sec.gov/files/data/fails-deliver-data/cnsfails202607a.zip"
    quiet.ledger.record_close(PublicClose(f"DEMOL-{day}", "DEMOL", day, 41.5, url))
    page = read(build(quiet), "ledger/index.html").text
    assert "Shadow mode: logged during the trial, not emailed" in page
    assert "30 days −42% SPY +3%" in page
    assert "Close when struck $41.50" in page
    assert "365 days due 1 Jul 2027" in page
    assert "too few results to average" in page


def test_averages_wait_for_enough_results_and_count_every_loser(
    quiet: State, build: Build, config: Config
) -> None:
    enough = config.ledger.min_results_to_average
    for i in range(enough):
        day = next_session(date(2026, 1, 5) + timedelta(days=i))
        entry = quiet.ledger.record_strike(strike(f"DEMO{chr(65 + i)}", day), 90)
        if i == enough - 1:
            assert "too few results" in read(build(quiet), "ledger/index.html").text
        won = i < 3
        quiet.ledger.record_mark(
            Mark(entry.id, 30, day + timedelta(days=30), 0.5 if won else -0.2, 0.01)
        )
    page = read(build(quiet), "ledger/index.html").text
    assert f"30 days {enough} −20% +1% 3 of {enough}" in page


def test_the_status_plate_changes_by_itself(quiet: State, build: Build) -> None:
    def plate() -> str:
        return (build(quiet) / "status.svg").read_text("utf-8")

    assert "ASSAY status: shadow mode, last survey 6 Jan 2027" in plate()
    quiet.mode.live_since = date(2027, 1, 7)
    assert "ASSAY status: live, last survey 6 Jan 2027" in plate()


def test_a_trial_that_was_not_passed_says_so(quiet: State, build: Build) -> None:
    quiet.mode.trial_since = date(2026, 12, 14)
    page = read(build(quiet)).text
    assert "Shadow mode, because its trial has not been passed yet" in page


def test_the_site_can_be_built_before_the_first_survey(
    config: Config, tmp_path: Path, build: Build
) -> None:
    out = build(State(tmp_path / "empty", config))
    assert "The drill has not started yet" in read(out).text
    assert "The shelves are empty" in read(out, "library/index.html").text
    assert "The first survey has not run yet" in read(out, "ledger/index.html").text
    assert "ASSAY status: shadow mode, no survey yet" in (out / "status.svg").read_text("utf-8")


def test_the_demonstration_is_labelled_on_every_page(state: State, build: Build) -> None:
    demo = Edition("https://someone.example/assay/demo/", EDITION.repository, demo=True)
    out = build(state, edition=demo)
    for name, page in pages(out):
        assert "This market and every company in it are invented" in page.text, name
        assert {"name": "robots", "content": "noindex"} in page.all("meta"), name


def test_the_backtest_is_told_in_full_losers_included(
    quiet: State, config: Config, tmp_path: Path
) -> None:
    folder = tmp_path / "research"

    def told(rules: str = config.fingerprint()) -> Page:
        made_up("development", rules).save(folder / "development.json")
        made_up("held-out", rules).save(folder / "held-out.json")
        out = tmp_path / rules
        Site(quiet, config, EDITION, NIGHT, trials(folder, config)).build(out)
        return read(out, "method/index.html")

    assert trials(folder, config) is None
    page = told()
    assert "The 48 strikes beat SPY over 30 days but trailed it over 90" in page.text
    assert "LOSS 21 Feb 2020, Invented Loser Inc 77.2 −29.0 −41%, SPY −12%" in page.text
    assert "* It had stopped trading by then" in page.text
    assert "The development years" in page.text
    assert "20 to 30 48 +3.6 +1.0 to +6.0 −3.6 −6.0 to −1.0 +3.6 −1.0 to +8.0 too few" in page.text
    assert "A threshold has changed" not in page.text
    assert "A threshold has changed since these results" in told("other-rules").text


def test_nothing_is_claimed_before_the_backtest_has_run(quiet: State, build: Build) -> None:
    page = read(build(quiet), "method/index.html").text
    assert "nothing is claimed for the method until it has" in page


def test_an_edition_describes_whatever_repository_it_runs_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SITE_URL", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "SomeOne/fork")
    edition = Edition.from_environment()
    assert edition.url == "https://someone.github.io/fork/"
    assert edition.repository == "https://github.com/SomeOne/fork"
    assert edition.path == "/fork/"
