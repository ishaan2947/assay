"""The website in a real browser, at the sizes people use. Run with: pytest tests/browser -m browser

Set BROWSER_CHANNEL to msedge or chrome to use one that is already installed.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from assay import config
from assay.cli import _build_demo
from assay.ops.state import State
from assay.site.build import Edition, Site
from assay.site.views import Trials
from tests.fixtures.results import made_up

sync_api = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.browser

PAGES = ("", "library/", "ledger/", "method/", "specimens/DEMOG-2026-12-28/",
         "specimens/DEMOA-2026-12-28/", "404.html", "../", "../method/")  # fmt: skip


#: Finds pictures that are squeezed, or that float in a box of the wrong shape.
BENT = """() => [...document.images].filter(image => {
  if (!image.getClientRects().length || getComputedStyle(image).objectFit === "cover") return false;
  const others = [...image.parentElement.querySelectorAll(":scope > source")];
  const shown = others.find(other => matchMedia(other.media).matches) ?? image;
  const meant = shown.getAttribute("width") / shown.getAttribute("height");
  return !(Math.abs(image.width / image.height / meant - 1) < 0.04);
}).map(image => image.currentSrc)"""


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass


class _Server(ThreadingHTTPServer):
    request_queue_size = 128


@pytest.fixture(scope="module")
def address(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The demonstration, served from /assay/demo/ as it is on GitHub Pages, inside a real site
    that has not surveyed anything yet but has a backtest to tell of."""
    root: Path = tmp_path_factory.mktemp("www")
    edition, rules = Edition("https://x.example/assay/", "https://x.example"), config.load()
    held_out, development = (
        made_up(period, rules.fingerprint()) for period in ("held-out", "development")
    )
    trials = Trials(held_out, development, outdated=False)
    night = datetime(2026, 12, 29, 4, tzinfo=UTC)
    Site(State(root / "state", rules), rules, edition, night, trials).build(root / "assay")
    _build_demo(root / "assay" / "demo", edition)
    server = _Server(("127.0.0.1", 0), partial(_Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/assay/demo/"
    server.shutdown()


@pytest.fixture(scope="module")
def browser() -> Iterator[sync_api.Browser]:
    with sync_api.sync_playwright() as play:
        yield play.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL"))


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [360, 820, 1280])
def test_every_page_fits_and_loads_cleanly(
    browser: sync_api.Browser, address: str, width: int, scheme: str
) -> None:
    page = browser.new_page(viewport={"width": width, "height": 900}, color_scheme=scheme)
    trouble: list[str] = []
    page.on("console", lambda m: trouble.append(m.text) if m.type == "error" else None)

    def failed(request: sync_api.Request) -> None:
        if request.failure != "net::ERR_ABORTED":  # Cut short by this test moving on.
            trouble.append(f"{request.failure}: {request.url}")

    page.on("requestfailed", failed)
    page.on("response", lambda r: trouble.append(r.url) if r.status >= 400 else None)
    for path in PAGES:
        page.goto(address + path)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path
        small = page.evaluate(
            """() => [...document.querySelectorAll("body *")].filter(e =>
                 [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()) &&
                 e.getClientRects().length && parseFloat(getComputedStyle(e).fontSize) < 13
               ).map(e => e.textContent.trim().slice(0, 40))"""
        )
        assert not small, (path, small)
        bent = page.evaluate(BENT)
        assert not bent, (path, bent)
    assert not trouble
    page.close()


def test_menu_links_are_big_enough_to_tap(browser: sync_api.Browser, address: str) -> None:
    page = browser.new_page(viewport={"width": 360, "height": 740})
    page.goto(address)
    sizes = [link.bounding_box() for link in page.locator(".nameplate nav a").all()]
    assert len(sizes) == 5
    assert all(box and box["height"] >= 44 for box in sizes)
    assert len({box["y"] for box in sizes if box}) == 1  # All on one line.
    page.close()


def test_the_library_can_be_searched_and_filtered(browser: sync_api.Browser, address: str) -> None:
    page = browser.new_page()
    page.goto(f"{address}library/")
    shown = page.locator(".core:visible")
    assert shown.count() == 7
    page.get_by_label("Find a company").fill("basalt")
    assert shown.count() == 1
    page.get_by_label("Strikes", exact=True).check()
    assert shown.count() == 0
    assert page.locator(".finder output").inner_text() == "No cores match"
    page.get_by_label("Find a company").fill("")
    assert shown.count() == 1
    assert "Demo Anorthite Instruments" in shown.first.inner_text()
    page.close()


def test_an_old_survey_admits_that_it_is_old(browser: sync_api.Browser, address: str) -> None:
    page = browser.new_page()
    warning = page.get_by_text("What you see here is out of date.")
    page.clock.set_fixed_time("2026-12-29T15:00:00Z")
    page.goto(address)
    assert not warning.is_visible()
    assert "11 hours ago" in page.locator(".status").inner_text()
    page.clock.set_fixed_time("2026-12-31T15:00:00Z")
    page.reload()
    assert warning.is_visible()
    page.close()
