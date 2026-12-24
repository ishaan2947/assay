from __future__ import annotations

import io
import zipfile
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from assay.data.http import PoliteClient
from assay.data.prices import PriceHistory
from assay.data.prices.alpaca import AlpacaPrices
from assay.data.prices.sec import SecPrices, file_name, published, read, split_factors
from assay.market_calendar import NEW_YORK, sessions_between
from assay.scoring.measure import fall

SESSION = date(2026, 3, 10)


class FakeAlpaca:
    """Answers like Alpaca's bars endpoint, for made-up tickers that split 4 for 1 in January.

    One of them, SPUN, also hands its owners half the business in December.
    """

    split_on = date(2026, 1, 15)
    spun_on = date(2025, 12, 10)

    def __init__(self, page_size: int = 500) -> None:
        self.page_size = page_size
        self.requests: list[dict[str, str]] = []

    def price(self, day: date, adjustment: str, symbol: str = "DEMO") -> float:
        adjusted = 100.0 + (day.toordinal() % 7)
        if symbol == "SPUN" and day < self.spun_on and adjustment != "all":
            adjusted *= 2
        return adjusted * (4 if adjustment == "raw" and day < self.split_on else 1)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        self.requests.append(q)
        start, end = date.fromisoformat(q["start"]), date.fromisoformat(q["end"])
        days = sessions_between(start, end)
        if q["timeframe"] == "1Week":
            days = sorted({d - timedelta(days=d.weekday()) for d in days})
        rows: list[tuple[str, dict[str, Any]]] = []
        for symbol in q["symbols"].split(","):
            if symbol == "GONE":
                continue
            for day in days:
                stamp = datetime(day.year, day.month, day.day, tzinfo=NEW_YORK).astimezone(UTC)
                friday = day + timedelta(days=4) if q["timeframe"] == "1Week" else day
                bar = {"t": stamp.isoformat().replace("+00:00", "Z"), "v": 1e6}
                rows.append((symbol, bar | {"c": self.price(friday, q["adjustment"], symbol)}))
        offset = int(q.get("page_token", 0))
        page: dict[str, list[dict[str, Any]]] = {}
        for symbol, bar in rows[offset : offset + self.page_size]:
            page.setdefault(symbol, []).append(bar)
        more = offset + self.page_size < len(rows)
        token = str(offset + self.page_size) if more else None
        return httpx.Response(200, json={"bars": page or None, "next_page_token": token})


@pytest.fixture
def alpaca() -> tuple[AlpacaPrices, FakeAlpaca]:
    fake = FakeAlpaca()
    client = PoliteClient("alpaca", per_second=1e6, transport=httpx.MockTransport(fake))
    return AlpacaPrices("id", "secret", client=client), fake


def test_recent_trading_follows_pages_and_skips_unknown_tickers(
    alpaca: tuple[AlpacaPrices, FakeAlpaca],
) -> None:
    prices, fake = alpaca
    seen = prices.recent(["DEMO", "BRK-B", "GONE", "not a ticker"], SESSION)
    assert set(seen) == {"DEMO", "BRK-B"}
    assert seen["DEMO"].last_session == SESSION
    assert seen["DEMO"].median_dollar_volume == pytest.approx(103e6, rel=0.05)
    assert "BRK.B" in fake.requests[0]["symbols"]
    assert all(q["feed"] == "sip" for q in fake.requests)


def test_histories_join_old_weeks_to_recent_days(alpaca: tuple[AlpacaPrices, FakeAlpaca]) -> None:
    prices, _ = alpaca
    history = prices.histories(["DEMO"], SESSION)["DEMO"]
    assert history.last_day == SESSION
    assert history.close_on(SESSION - timedelta(days=5 * 365)) is not None
    # Adjusted prices ignore the split, and the factor restores old share counts.
    assert max(history.close) < 107
    assert history.factor_on(date(2025, 6, 2)) == pytest.approx(4)
    assert history.factor_on(date(2026, 2, 20)) == pytest.approx(1)


def test_a_spin_off_is_not_mistaken_for_a_crash(alpaca: tuple[AlpacaPrices, FakeAlpaca]) -> None:
    prices, fake = alpaca
    found = prices.histories(["DEMO", "SPUN"], SESSION)
    steady, spun = fall(found["DEMO"], SESSION, 200), fall(found["SPUN"], SESSION, 200)
    assert steady is not None
    assert spun is not None
    assert spun.depth == steady.depth < 0.07
    # A market value from before still counts the business that has since left.
    before = fake.spun_on - timedelta(days=30)
    assert found["SPUN"].close_on(before) == pytest.approx(
        2 * (found["DEMO"].close_on(before) or 0)
    )


def test_total_return_needs_a_price_on_the_first_day(
    alpaca: tuple[AlpacaPrices, FakeAlpaca],
) -> None:
    prices, fake = alpaca
    start = date(2026, 2, 2)
    expected = fake.price(SESSION, "all") / fake.price(start, "all") - 1
    found = prices.performance(["DEMO"], start, SESSION)["DEMO"]
    assert found.total_return == pytest.approx(expected)
    assert found.last_session == SESSION
    assert prices.performance(["DEMO"], date(2026, 2, 1), SESSION) == {}  # A Sunday.


def test_licensed_prices_are_marked_private(alpaca: tuple[AlpacaPrices, FakeAlpaca]) -> None:
    assert alpaca[0].publishable is False
    assert SecPrices().publishable is True


def sec_file(*rows: str) -> bytes:
    header = "SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as bundle:
        bundle.writestr(
            "cnsfails202603a.txt", "\r\n".join([header, *rows, "Trailer record count 3"])
        )
    return out.getvalue()


def test_the_sec_price_belongs_to_the_session_before_settlement() -> None:
    archive = sec_file(
        "20260310|000000001|DEMO|1200|DEMO TEST DATA INC|41.25",
        "20260309|000000001|DEMO|900|DEMO TEST|DATA INC|40.50",
        "20260309|000000002|NONE|900|NO PRICE GIVEN|.",
    )
    assert read(archive).rows() == [
        (date(2026, 3, 9), "000000001", "DEMO", 41.25),
        (date(2026, 3, 6), "000000001", "DEMO", 40.50),
    ]
    prices = SecPrices()
    prices.add(archive)
    assert prices.closes(["DEMO", "NONE"], date(2026, 3, 9)) == {"DEMO": 41.25}


def test_the_sec_is_asked_where_its_files_are() -> None:
    """These spellings and folders are all in use on the real page."""
    page = """
      <a href="/files/data/other/fails-deliver-data/cnsfails202605a.zip">May 2026, first half</a>
      <a href="/files/data/fails-deliver-data/cnsfails201910a_0.zip">October 2019, first half</a>
      <a href="https://www.sec.gov/files/node/add/data_distribution/cnsfails202002b.zip">Feb</a>
      <a href="/files/data/fails-deliver-data/cnsp_sec_fails_2004q1.zip">2004, first quarter</a>
    """
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=page))
    client = PoliteClient("SEC EDGAR", per_second=1e6, transport=transport)
    files = "https://www.sec.gov/files"
    assert published(client) == {
        "cnsfails202605a": f"{files}/data/other/fails-deliver-data/cnsfails202605a.zip",
        "cnsfails201910a": f"{files}/data/fails-deliver-data/cnsfails201910a_0.zip",
        "cnsfails202002b": f"{files}/node/add/data_distribution/cnsfails202002b.zip",
    }


def test_file_names_cover_half_a_month() -> None:
    assert file_name(date(2026, 3, 15)) == "cnsfails202603a"
    assert file_name(date(2026, 3, 16)) == "cnsfails202603b"


DAYS = [date(2026, 1, 12) + timedelta(days=i) for i in range(4)]


def test_a_split_is_undone_when_the_share_count_agrees() -> None:
    shares = [(date(2025, 11, 1), 100e6), (date(2026, 2, 1), 398e6)]
    assert split_factors(DAYS, [400, 404, 100, 101], shares) == [4, 4, 1, 1]


def test_a_reverse_split_is_undone_too() -> None:
    shares = [(date(2025, 11, 1), 100e6), (date(2026, 2, 1), 10.1e6)]
    assert split_factors(DAYS, [1.0, 1.0, 10.2, 10.0], shares) == [0.1, 0.1, 1, 1]


@pytest.mark.parametrize("shares", [[], [(date(2025, 11, 1), 100e6), (date(2026, 2, 1), 101e6)]])
def test_a_real_collapse_is_never_mistaken_for_a_split(shares: list[tuple[date, float]]) -> None:
    assert split_factors(DAYS, [400, 404, 101, 100], shares) == [1, 1, 1, 1]


def test_market_value_is_right_across_a_split() -> None:
    history = PriceHistory.build(DAYS, [100, 101, 100, 101], [4, 4, 1, 1])
    reported_before_the_split = 100e6 * history.factor_on(DAYS[0])
    close = history.close_on(DAYS[3])
    assert close is not None
    assert close * reported_before_the_split == pytest.approx(101 * 400e6)


def test_stale_prices_are_not_current_prices() -> None:
    history = PriceHistory.build(DAYS, [1, 2, 3, 4])
    assert history.close_on(DAYS[-1] + timedelta(days=7)) == 4
    assert history.close_on(DAYS[-1] + timedelta(days=8)) is None
    assert history.close_on(DAYS[0] - timedelta(days=1)) is None
    assert len(history.until(DAYS[1])) == 2


def test_disordered_history_is_refused() -> None:
    with pytest.raises(ValueError, match="increase"):
        PriceHistory.build([DAYS[1], DAYS[0]], [1, 2])
