from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from assay.data.http import NotFoundError, Pacer, PoliteClient, ProviderError, in_parallel


def client(responses: list[httpx.Response | Exception], waits: list[float]) -> PoliteClient:
    queue = iter(responses)

    def handler(_: httpx.Request) -> httpx.Response:
        item = next(queue)
        if isinstance(item, Exception):
            raise item
        return item

    return PoliteClient(
        "test",
        per_second=1e6,
        transport=httpx.MockTransport(handler),
        sleep=waits.append,
    )


def test_a_transient_failure_is_retried() -> None:
    waits: list[float] = []
    c = client(
        [httpx.Response(503), httpx.ConnectError("x"), httpx.Response(200, text="ok")], waits
    )
    assert c.get_text("https://example.test/a") == "ok"
    assert len([w for w in waits if w > 0.01]) == 2


def test_a_permanent_failure_is_not_retried() -> None:
    c = client([httpx.Response(403), httpx.Response(200)], [])
    with pytest.raises(ProviderError) as error:
        c.get_text("https://example.test/a")
    assert error.value.status == 403


def test_missing_is_its_own_error() -> None:
    with pytest.raises(NotFoundError):
        client([httpx.Response(404)], []).get_text("https://example.test/a")


def test_retry_after_is_respected() -> None:
    waits: list[float] = []
    c = client([httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200)], waits)
    c.get_text("https://example.test/a")
    assert max(waits) == pytest.approx(7, abs=0.1)


def test_it_gives_up_eventually() -> None:
    with pytest.raises(ProviderError, match="after 4 attempts"):
        client([httpx.Response(500)] * 4, []).get_text("https://example.test/a")


def test_query_strings_never_reach_errors_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="assay")
    with pytest.raises(ProviderError) as error:
        client([httpx.Response(500)] * 4, []).get_text(
            "https://example.test/a", {"apiKey": "hunter2"}
        )
    assert "hunter2" not in str(error.value)
    assert "hunter2" not in caplog.text


class Cut(httpx.SyncByteStream):
    """A download whose connection drops halfway."""

    def __iter__(self) -> Iterator[bytes]:
        yield b"half of i"
        raise httpx.ReadError("x")


def test_a_download_that_breaks_off_starts_again(tmp_path: Path) -> None:
    waits: list[float] = []
    responses = [
        httpx.Response(200, stream=Cut()),
        httpx.Response(503),
        httpx.Response(200, content=b"it all"),
    ]
    path = tmp_path / "new folder" / "big.zip"
    client(list(responses), waits).save("https://example.test/big.zip", path)
    assert path.read_bytes() == b"it all"
    assert [p.name for p in path.parent.iterdir()] == ["big.zip"]
    assert len([w for w in waits if w > 0.01]) == 2


def test_a_download_that_never_finishes_leaves_nothing_that_looks_finished(tmp_path: Path) -> None:
    path = tmp_path / "big.zip"
    with pytest.raises(ProviderError, match="after 4 attempts"):
        client([httpx.Response(200, stream=Cut()) for _ in range(4)], []).save(
            "https://example.test/big.zip", path
        )
    assert not path.exists()
    with pytest.raises(NotFoundError):
        client([httpx.Response(404)], []).save("https://example.test/big.zip", path)
    assert not path.exists()


def test_the_pacer_spaces_requests_evenly() -> None:
    now = [0.0]
    waits: list[float] = []
    pacer = Pacer(per_second=10, clock=lambda: now[0], sleep=waits.append)
    for _ in range(4):
        pacer.wait()
    assert waits == pytest.approx([0.1, 0.2, 0.3])


def test_parallel_work_keeps_its_order() -> None:
    assert in_parallel(lambda n: n * n, range(50)) == [n * n for n in range(50)]
