"""Rebuild everything in the README that comes from the code: its art, the layer table, the results.

    python tools/readme.py          write it all again
    python tools/readme.py --check  only say what is out of date

The README then cannot disagree with the thresholds or with the backtest.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from assay import config
from assay.acid import TESTS
from assay.core_sample.banner import BANNER, CARD, NARROW, nameplate
from assay.core_sample.flowsheet import flowsheet, narrow, wide
from assay.core_sample.lithology import ROCKS
from assay.core_sample.plate import to_png
from assay.research.report import markdown
from assay.site.labels import KEY, LAYERS
from assay.site.views import trials

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"


def layers() -> str:
    """Two columns only, because a phone has room for no more."""
    weights = config.load().composite.weights
    rows = [
        f"| **{LAYERS[name][0]}**<br>{weights[name]:g} points<br>{ROCKS[name].name} "
        f"| {LAYERS[name][1]} {KEY[name]} |"
        for name in reversed(config.LAYER_NAMES)
    ]
    return "\n".join(["| Layer | The question |", "|---|---|", *rows])


def results() -> str:
    rules = config.load()
    found = trials(ROOT / "research", rules)
    fixed = "The rules were fixed and committed before any backtest was run."
    if found is None:
        return f"Not known yet. {fixed} It has not been run, and nothing is claimed until it has."
    before = rules.backtest.development_end.year + 1
    paragraphs = [
        f"{fixed} They were then replayed over past years from the SEC's own archives, using "
        f"only what had been published by each day. The years from {before} on were held back and "
        "scored once.",
        markdown(found.held_out),
        "The [method page](https://ishaan2947.github.io/assay/method/#backtest) lists every "
        "strike, losers included, and says what the replay cannot show.",
    ]
    if found.outdated:
        paragraphs.insert(1, "**A threshold has changed since. This no longer describes ASSAY.**")
    return "\n\n".join(paragraphs)


def rebuilt(text: str) -> str:
    """The README with every generated block filled in afresh."""
    for name, make in (("layers", layers), ("results", results)):
        block = re.compile(rf"(<!-- {name}: .*? -->\n).*?(<!-- /{name} -->)", re.S)
        if not block.search(text):
            raise ValueError(f"the README has no {name} block")
        text = block.sub(lambda found, make=make: f"{found[1]}{make()}\n{found[2]}", text)
    return text


def main() -> int:
    rules = config.load()
    wanted = {
        README: rebuilt(README.read_text("utf-8")),
        ROOT / "docs" / "banner.svg": nameplate(rules, BANNER),
        ROOT / "docs" / "banner-narrow.svg": nameplate(rules, NARROW),
        ROOT / "docs" / "flowsheet.svg": flowsheet(rules, wide(), len(TESTS)),
        ROOT / "docs" / "flowsheet-narrow.svg": flowsheet(rules, narrow(), len(TESTS)),
    }
    stale = [p for p, text in wanted.items() if not p.exists() or p.read_text("utf-8") != text]
    if "--check" in sys.argv[1:]:
        for path in stale:
            print(f"{path.relative_to(ROOT)} is out of date. Run: python tools/readme.py")
        return 1 if stale else 0
    for path in stale:
        path.write_text(wanted[path], "utf-8", newline="\n")
        print(f"wrote {path.relative_to(ROOT)}")
    if stale:  # A picture for GitHub's own link previews, which has to be uploaded by hand.
        (ROOT / "docs" / "social-preview.png").write_bytes(to_png(nameplate(rules, CARD), 1280))
    return 0


if __name__ == "__main__":
    sys.exit(main())
