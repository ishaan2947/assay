"""The optional editor: it may change how an alert reads, never what it says."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Sequence
from typing import Any

import httpx2
import pytest
from anthropic import Anthropic
from hypothesis import example, given
from hypothesis import strategies as st

from assay.alerts.polish import JOINING, MODEL, Claude, fault, plain, polish
from assay.alerts.words import bullets, risk

from .test_words import specimen

GIVEN = (
    "[Earns 31% on invested capital] and [turns 24% of revenue into free cash].",
    "[Shares are 41% off their 52-week high] while [sales, profit and cash grew].",
    "[Revenue up 12% on a year ago], [operating margin up 1.4 points].",
)
PLAIN = tuple(map(plain, GIVEN))
BETTER = (
    "It [earns 31% on invested capital] and [turns 24% of revenue into free cash].",
    "[Shares are 41% off their 52-week high], yet [sales, profit and cash grew].",
    "[Revenue up 12% on a year ago], with [operating margin up 1.4 points].",
)


class Scripted:
    """An editor that always gives the same answer."""

    def __init__(self, *lines: str) -> None:
        self.lines = lines
        self.shown: Sequence[str] = ()

    def reword(self, lines: Sequence[str]) -> Sequence[str]:
        self.shown = lines
        return self.lines


def test_a_better_wording_is_used() -> None:
    assert polish(GIVEN, Scripted(*BETTER)) == (
        "It earns 31% on invested capital and turns 24% of revenue into free cash.",
        "Shares are 41% off their 52-week high, yet sales, profit and cash grew.",
        "Revenue up 12% on a year ago, with operating margin up 1.4 points.",
    )


def test_facts_may_be_regrouped() -> None:
    reply = (
        "[Revenue up 12% on a year ago] and [operating margin up 1.4 points].",
        "Meanwhile [shares are 41% off their 52-week high]; [sales, profit and cash grew].",
        "It [turns 24% of revenue into free cash] and [earns 31% on invested capital].",
    )
    assert fault(GIVEN, reply) is None


CASH = "[turns 24% of revenue into free cash]"
BOTH = f"[earns 31% on invested capital] and {CASH}."
BAD_FIRST_LINES = {
    "a changed figure": f"[Earns 32% on invested capital] and {CASH}.",
    "swapped figures": "[Earns 24% on invested capital] and [turns 31% of revenue into free cash].",
    "a rounded figure": f"[Earns 30% on invested capital] and {CASH}.",
    "a missing fact": "[Earns 31% on invested capital].",
    "a repeated fact": "[Earns 31% on invested capital], [earns 31% on invested capital] and "
    "[turns 24% of revenue into free cash].",
    "a new figure": f"Up 9%, it {BOTH}",
    "a new figure inside brackets": f"[Up 9%] and {BOTH}",
    "a figure in words": f"Once in twenty years it {BOTH}",
    "a name": f"Apple {BOTH}",
    "an opinion": f"This cheap company {BOTH}",
    "advice": f"Buy, as it {BOTH}",
    "a denial": f"It never {BOTH}",
    "a reason": f"Because of demand it {BOTH}",
    "a link": f"https://example.com {BOTH}",
    "markup": f"<b>It</b> {BOTH}",
    "an emoji": f"🚀 {BOTH}",
    "two sentences": f"It is a company. It {BOTH}",
    "a line break": f"It\n{BOTH}",
    "no space": "[Earns 31% on invested capital]and [turns 24% of revenue into free cash].",
    "no full stop": BOTH.removesuffix("."),
    "no brackets": "Earns 31% on invested capital and turns 24% of revenue into free cash.",
    "too many words": f"This is a company that has a business which still {BOTH}",
    "nothing": "",
}


@pytest.mark.parametrize("line", BAD_FIRST_LINES.values(), ids=BAD_FIRST_LINES)
def test_one_wrong_line_and_the_rules_have_the_last_word(line: str) -> None:
    assert polish(GIVEN, Scripted(line, *BETTER[1:])) == PLAIN


def test_it_may_not_write_more_lines_than_it_was_given() -> None:
    split = ("[Earns 31% on invested capital].", f"It {CASH}.", *BETTER[1:])
    assert polish(GIVEN, Scripted(*split)) == PLAIN
    assert polish(GIVEN, Scripted()) == PLAIN


def test_every_line_keeps_a_figure() -> None:
    fall, grew, growth = "[shares are 41% off their high]", "[sales grew]", "[revenue up 12%]"
    lines = (f"{fall} while {grew}.", f"{growth}.")
    assert fault(lines, (f"{growth} while {grew}.", f"{fall}.")) is None
    assert (
        fault(lines, (f"{growth} while {fall}.", f"{grew}.")) == "it wrote a line without a figure"
    )


def numbers(lines: Sequence[str]) -> list[str]:
    return sorted(re.findall(r"\d[\d.,]*", " ".join(lines)))


def words(lines: Sequence[str]) -> set[str]:
    return set(re.findall(r"[a-z]+", " ".join(lines).lower()))


FACTS = [fact for line in GIVEN for fact in re.findall(r"\[.+?\]", line)]
SCRAPS = st.sampled_from(
    [
        *FACTS,
        *map(str.lower, FACTS),
        "[earns 99% on invested capital]",
        *sorted(JOINING),
        "buy",
        "9%",
    ]
)
LINES = st.lists(SCRAPS, min_size=1, max_size=4).map(lambda bits: " ".join(bits) + ".")
SHUFFLED = st.permutations(FACTS).map(
    lambda f: (f"{f[0]} and {f[1]}.", f"{f[2]}, {f[3]}.", f"{f[4]} while {f[5]}.")
)


@given(st.one_of(st.lists(LINES, max_size=4), SHUFFLED, st.lists(st.text(max_size=80), max_size=4)))
@example(BETTER)
def test_whatever_comes_back_the_reader_gets_the_same_facts(reply: Sequence[str]) -> None:
    sent = polish(GIVEN, Scripted(*reply))
    assert numbers(sent) == numbers(PLAIN)
    assert words(PLAIN) - JOINING <= words(sent) <= words(PLAIN) | JOINING
    assert len(sent) <= len(PLAIN)


def test_no_editor_is_shown_the_risk() -> None:
    s = specimen()
    editor = Scripted()
    lines = bullets(s, editor)
    assert lines == bullets(s)
    assert lines[-1] == risk(s)
    assert len(editor.shown) == 4
    assert "risk" not in " ".join(editor.shown).lower()


def test_an_editor_that_fails_never_stops_an_alert(caplog: pytest.LogCaptureFixture) -> None:
    class Broken:
        def reword(self, lines: Sequence[str]) -> Sequence[str]:
            raise TimeoutError("a message that might quote something private")

    assert polish(GIVEN, Broken()) == PLAIN
    assert "TimeoutError" in caplog.text
    assert "private" not in caplog.text


# Claude, with Anthropic's own library talking to a stand-in for their server


def claude(respond: Callable[[httpx2.Request], httpx2.Response]) -> Claude:
    web = httpx2.Client(transport=httpx2.MockTransport(respond))
    client = Anthropic(
        api_key="not-a-real-key", http_client=web, max_retries=0, base_url="https://api.example"
    )
    return Claude("not-a-real-key", client=client)


def message(text: str, stop_reason: str = "end_turn") -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": [{"type": "text", "text": text}] if text else [],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        },
    )


def test_claude_is_asked_for_lines_and_nothing_else() -> None:
    asked: list[dict[str, Any]] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        asked.append(json.loads(request.content))
        return message(json.dumps({"lines": BETTER}))

    assert polish(GIVEN, claude(respond)) == tuple(map(plain, BETTER))
    (body,) = asked
    assert body["model"] == MODEL
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["messages"] == [{"role": "user", "content": "\n".join(GIVEN)}]
    assert not {"temperature", "tools", "metadata"} & set(body)


@pytest.mark.parametrize(
    "answer",
    [
        message(json.dumps({"lines": BETTER}), "refusal"),
        message("", "refusal"),
        message('{"lines": ["[Earns 31%', "max_tokens"),
        message(json.dumps({"lines": BETTER}), "schema_enforcement_failed"),
        message("Sure! Here you go."),
        httpx2.Response(401, json={"error": {"type": "authentication_error"}}),
        httpx2.Response(529, json={"error": {"type": "overloaded_error"}}),
    ],
    ids=[
        "refused",
        "refused at once",
        "cut short",
        "off schema",
        "chatty",
        "bad key",
        "overloaded",
    ],
)
def test_without_a_usable_answer_the_rules_have_the_last_word(answer: httpx2.Response) -> None:
    assert polish(GIVEN, claude(lambda _: answer)) == PLAIN


def test_the_library_it_needs_may_be_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)
    assert polish(GIVEN, Claude("not-a-real-key")) == PLAIN
