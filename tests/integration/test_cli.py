"""The command line, used exactly as the workflow uses it."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from assay import cli
from assay.config import Config
from assay.demo import STORY_ENDS, DemoMarket
from assay.ops.state import State

KEYS = ("ALPACA_KEY_ID", "ALPACA_SECRET_KEY", "SEC_CONTACT_EMAIL", "RESEND_API_KEY", "ALERT_EMAIL")


@pytest.fixture(autouse=True)
def workflow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A GitHub runner with no secrets set."""
    for name in (*KEYS, "SMTP_HOST", "ALERT_FROM", "SITE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/assay")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def outputs(folder: Path) -> dict[str, str]:
    text = (folder / "output").read_text("utf-8")
    return {m[1]: m[3] for m in re.finditer(r"(\w+)<<(\w+)\n(.*?)\n?\2\n", text, re.S)}


def test_a_night_from_survey_to_website(
    workflow: Path, config: Config, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    market = DemoMarket(ordinary=20)
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "someone@example.com")
    monkeypatch.setattr(cli, "Edgar", lambda _: market.edgar())
    monkeypatch.setattr(cli, "_prices", lambda _: market.prices())
    monkeypatch.setattr(cli.config, "load", lambda: config)
    monkeypatch.setattr(cli, "_now", lambda: datetime(2026, 12, 29, 4, 0, tzinfo=UTC))

    assert cli.main(["run", "--scheduled"]) == 0
    told = outputs(workflow)
    assert (told["day"], told["worked"], told["problems"]) == ("28 Dec 2026", "true", "")
    assert told["alerts"] == "0"  # Struck, but the trial has only just begun.
    assert "1 struck" in (workflow / "summary").read_text("utf-8")
    state = State(workflow / "state", config)
    assert state.mode.trial_since == STORY_ENDS
    assert len(state.ledger.strikes()) == 1

    (workflow / "output").unlink()
    assert cli.main(["run", "--scheduled"]) == 0
    assert outputs(workflow)["worked"] == "false"
    assert len(State(workflow / "state", config).ledger.entries) == 1

    capsys.readouterr()
    assert cli.main(["verify"]) == 0
    assert "Ledger: 1 entries, chain intact" in capsys.readouterr().out
    assert cli.main(["site"]) == 0
    assert "https://someone.github.io/assay/" in (workflow / "_site/index.html").read_text("utf-8")
    assert "invented" in (workflow / "_site/demo/index.html").read_text("utf-8")
    assert "TEST." in (workflow / "_site/demo/email/index.html").read_text("utf-8")


def test_a_missing_key_is_named_and_reported(
    workflow: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["run"]) == 1
    assert "SEC_CONTACT_EMAIL is not set" in capsys.readouterr().err
    assert "SEC_CONTACT_EMAIL is not set" in outputs(workflow)["problems"]
    assert not (workflow / "state").exists()


def test_a_simulated_failure_is_reported_but_never_recorded(workflow: Path) -> None:
    assert cli.main(["run", "--simulate-failure"]) == 1
    assert outputs(workflow)["problems"] == "alpaca: this outage was simulated by request"
    assert not (workflow / "state").exists()


def test_sending_needs_no_keys_when_there_is_nothing_to_send(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["send"]) == 0
    assert "nothing to send" in capsys.readouterr().out


def test_a_test_email_is_unmistakably_a_test(workflow: Path) -> None:
    assert cli.main(["test-email", "--folder", "mail"]) == 0
    (page,) = (workflow / "mail").glob("*.html")
    (plain,) = (workflow / "mail").glob("*.txt")
    assert "<title>[TEST] ASSAY strike: DEMOA" in page.read_text("utf-8")
    assert "TEST" in plain.read_text("utf-8")


def test_any_mail_server_can_replace_resend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEND_API_KEY", "x")
    assert cli._mailer().name == "Resend"
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    monkeypatch.setenv("SMTP_USER", "someone@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "x")
    assert cli._mailer().name == "SMTP"
