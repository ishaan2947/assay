"""Optional: lets a language model smooth the wording of an alert, without having to trust it.

The rules write every fact in square brackets. An editor may regroup the facts and change the words
between them. It has to hand each fact back word for word, and it may add nothing but plain joining
words, which leaves no room for a new number, name, reason or opinion. If it breaks a rule, fails,
or was never asked for, the alert goes out exactly as the rules wrote it.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol

from pydantic import BaseModel

if TYPE_CHECKING:
    from anthropic import Anthropic

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-6"
MAX_WORDS, MAX_LETTERS = 16, 78  # One line of an email, or two on a phone.
#: The only words an editor may add. None of them can change what a fact says.
JOINING = frozenset({
    "a", "also", "although", "and", "as", "business", "but", "company", "even", "has", "is", "it",
    "its", "meanwhile", "plus", "still", "that", "the", "this", "though", "which", "while", "with",
    "yet",
})  # fmt: skip
_FACT = re.compile(r"\[([^\[\]]+)\]")
_PIECE = r"(?:\[[^\[\]]+\]|[A-Za-z]+)"
#: Facts and words with single spaces between them, perhaps a comma or two, and a full stop.
_LINE = re.compile(rf"{_PIECE}(?:[,;]? {_PIECE})*\.")

_BRIEF = f"""\
You edit the bullet points of a short email about one company's shares. Facts are in square \
brackets. Make the lines read naturally: you may reorder and regroup the facts, and change the \
words between them. If a line already reads well, leave it alone.

Keep every fact exactly once, word for word, still in its square brackets. Between facts, use only \
commas, semicolons and these words: {", ".join(sorted(JOINING))}.

Write no more lines than you were given. Each one is a single sentence of at most {MAX_WORDS} \
words and {MAX_LETTERS} characters that ends with a full stop and contains at least one figure."""


class Editor(Protocol):
    """Anything that can suggest a smoother wording."""

    def reword(self, lines: Sequence[str]) -> Sequence[str]: ...


def plain(line: str) -> str:
    """The line as a reader sees it. Facts hold no names, so only the first letter is a capital."""
    return _FACT.sub(r"\1", line).capitalize()


def _facts(lines: Sequence[str]) -> list[str]:
    return sorted(fact.lower() for line in lines for fact in _FACT.findall(line))


def fault(given: Sequence[str], reply: Sequence[str]) -> str | None:
    """What is wrong with a reply, or None if it says what it was given and nothing else."""
    if not 0 < len(reply) <= len(given):
        return "it wrote the wrong number of lines"
    if _facts(reply) != _facts(given):
        return "it changed, dropped or repeated a fact"
    for line in reply:
        if not _LINE.fullmatch(line):
            return "it used something other than facts, words and commas"
        if not set(re.findall("[a-z]+", _FACT.sub(" ", line).lower())) <= JOINING:
            return "it added words of its own"
        if not re.search(r"\d", line):
            return "it wrote a line without a figure"
        if len(plain(line)) > MAX_LETTERS or len(plain(line).split()) > MAX_WORDS:
            return "it wrote a line that is too long"
    return None


def polish(lines: Sequence[str], editor: Editor | None) -> tuple[str, ...]:
    """The lines as the editor would put them, or as they were if it got anything wrong."""
    if editor is not None:
        try:
            reply = tuple(editor.reword(lines))
            wrong = fault(lines, reply)
        except Exception as error:  # Whatever goes wrong in here, the alert still has to go out.
            reply, wrong = (), f"it failed with {type(error).__name__}"
        if wrong is None:
            return tuple(map(plain, reply))
        log.warning("the editor was overruled, because %s", wrong)
    return tuple(map(plain, lines))


class _Reply(BaseModel):
    lines: list[str]


class Claude:
    """Anthropic's Claude. It is not free: each alert costs its owner about a cent."""

    def __init__(self, api_key: str, *, client: Anthropic | None = None) -> None:
        self._key = api_key
        self._client = client

    def reword(self, lines: Sequence[str]) -> Sequence[str]:
        from anthropic import Anthropic  # Only installed if it is wanted.

        client = self._client or Anthropic(api_key=self._key, timeout=60, max_retries=1)
        answer = client.beta.messages.parse(
            model=MODEL,
            max_tokens=4000,
            output_config={"effort": "low"},
            output_format=_Reply,
            system=_BRIEF,
            messages=[{"role": "user", "content": "\n".join(lines)}],
            # Should a safety filter misfire, the API may ask another Claude model instead.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if answer.stop_reason != "end_turn" or answer.parsed_output is None:
            raise ValueError(f"no usable answer: {answer.stop_reason}")
        return answer.parsed_output.lines
