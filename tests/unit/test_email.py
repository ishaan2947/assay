from __future__ import annotations

import json
import smtplib
from datetime import date
from email import message_from_bytes
from email.policy import default
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx
import pytest

from assay.alerts.email import Email, compose
from assay.alerts.providers import DeliveryError, Outfolder, Resend, Smtp, as_message
from assay.config import load
from assay.data.http import PoliteClient
from assay.record import Source
from tests.unit.test_words import specimen

CFG = load()
SITE = "https://demo.example/assay/"
FILING = "https://www.sec.gov/Archives/edgar/data/1/demo.htm"


def letter(**changes: Any) -> Email:
    s = specimen(
        name="Demo & Sons <Test Data>",
        sources=(Source(label="Annual report", filed=date(2026, 2, 4), url=FILING),),
    )
    options: dict[str, Any] = {
        "price": 41.2, "on": date(2026, 12, 28), "config": CFG, "site": SITE, "key": "demo-key",
    }  # fmt: skip
    return compose(s, **{**options, **changes})


def test_the_subject_follows_the_agreed_format() -> None:
    line = letter().subject
    assert line.startswith("ASSAY strike: DEMO, ")
    assert len(line.removeprefix("ASSAY strike: DEMO, ").split()) < 8
    assert letter(test=True).subject.startswith("[TEST] ASSAY strike: ")


@pytest.mark.parametrize("part", ["html", "text"])
def test_both_versions_say_the_same_things(part: str) -> None:
    body = getattr(letter(), part)
    for needed in (
        "$41.20",
        "80.0 of 100",
        "Monday 28 December 2026",
        "https://demo.example/assay/specimens/DEMO-2026-12-28/",
        FILING,
        "Annual report, 4 Feb 2026",
        "Biggest risk:",
        "Research lead, not financial advice.",
    ):
        assert needed in body, needed
    assert "TEST" not in body.replace("Test", "")
    assert "TEST" in getattr(letter(test=True), part)


def test_company_names_cannot_break_the_page() -> None:
    html = letter().html
    assert "Demo &amp; Sons &lt;Test Data&gt;" in html
    assert "<Test Data>" not in html


def test_the_html_is_well_formed_and_small_enough_for_gmail() -> None:
    html = letter().html
    assert len(html.encode()) < 100_000  # Gmail cuts messages off at 102 KB.
    open_tags: list[str] = []

    class Balance(HTMLParser):
        def handle_starttag(self, tag: str, attrs: Any) -> None:
            if tag not in ("meta", "img", "br", "hr"):
                open_tags.append(tag)

        def handle_endtag(self, tag: str) -> None:
            assert open_tags.pop() == tag

    Balance().feed(html)
    assert open_tags == []
    assert "<svg" not in html
    assert 'src="cid:core-sample"' in html
    assert letter().images[0].png.startswith(b"\x89PNG")


def resend(handler: Any) -> Resend:
    client = PoliteClient(
        "Resend", per_second=1e6, transport=httpx.MockTransport(handler), sleep=lambda _: None
    )
    return Resend("demo", client=client)


def test_resend_gets_the_key_the_picture_and_both_versions() -> None:
    seen: list[httpx.Request] = []

    def accept(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "receipt-1"})

    assert resend(accept).send(letter(), "someone@example.com") == "receipt-1"
    body = json.loads(seen[0].content)
    assert seen[0].headers["idempotency-key"] == "demo-key"
    assert body["to"] == ["someone@example.com"]
    assert body["from"].endswith("<onboarding@resend.dev>")
    assert body["html"]
    assert body["text"]
    assert body["attachments"][0]["content_id"] == "core-sample"


def test_a_hiccup_is_retried_under_the_same_key() -> None:
    answers = iter([httpx.Response(500), httpx.Response(200, json={"id": "ok"})])
    keys = []

    def flaky(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["idempotency-key"])
        return next(answers)

    assert resend(flaky).send(letter(), "someone@example.com") == "ok"
    assert keys == ["demo-key", "demo-key"]


def test_a_repeat_of_a_delivered_email_counts_as_delivered() -> None:
    refusal = {"name": "invalid_idempotent_request", "message": "Same key, different payload"}
    provider = resend(lambda _: httpx.Response(409, json=refusal))
    assert "earlier" in provider.send(letter(), "someone@example.com")


def test_a_refusal_never_repeats_the_address() -> None:
    """Resend's own error text quotes the account owner's address."""
    refusal = {
        "name": "validation_error",
        "message": "You can only send testing emails to your own address (owner@example.com)",
    }
    provider = resend(lambda _: httpx.Response(403, json=refusal))
    with pytest.raises(DeliveryError) as caught:
        provider.send(letter(), "someone@example.com")
    assert "validation_error" in str(caught.value)
    assert "ALERT_EMAIL has to be exactly that one" in str(caught.value)
    assert "@" not in str(caught.value)


def test_smtp_messages_carry_everything_inside(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = bytes(as_message(letter(), "ASSAY <assay@example.com>", "someone@example.com"))
    message = message_from_bytes(raw, policy=default)
    kinds = [part.get_content_type() for part in message.walk()]
    assert kinds == [
        "multipart/alternative", "text/plain", "multipart/related", "text/html", "image/png",
    ]  # fmt: skip

    class Refuses:
        def __init__(self, *_: Any, **__: Any) -> None:
            raise smtplib.SMTPConnectError(421, b"someone@example.com is not welcome")

    monkeypatch.setattr(smtplib, "SMTP", Refuses)
    with pytest.raises(DeliveryError) as caught:
        Smtp("mail.example", 587, "u", "p", "a@example.com").send(letter(), "someone@example.com")
    assert "@" not in str(caught.value)


def test_a_dry_run_writes_files_and_sends_nothing(tmp_path: Path) -> None:
    Outfolder(tmp_path).send(letter(), "someone@example.com")
    names = {p.name for p in tmp_path.iterdir()}
    assert names == {"demo-key.html", "demo-key.txt", "demo-key.eml", "DEMO-2026-12-28.png"}
