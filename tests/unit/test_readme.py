"""The README has to agree with the code, and the shop window has to be in order."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from assay.config import load
from assay.core_sample.banner import BANNER, CARD, NARROW, nameplate, perfect_core
from assay.core_sample.flowsheet import flowsheet, narrow, overflows, wide
from assay.site.labels import ACID

ROOT = Path(__file__).parents[2]
README = (ROOT / "README.md").read_text("utf-8")
DECISIONS = (ROOT / "DECISIONS.md").read_text("utf-8")
WORDS = {"three": 3, "fourteen": 14}


def test_everything_generated_is_up_to_date() -> None:
    check = [sys.executable, "tools/readme.py", "--check"]
    done = subprocess.run(check, cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_numbers_in_the_text_are_the_ones_in_force() -> None:
    rules = load()
    cooldown = rules.alerts.ticker_cooldown_days
    assert f"one a day, two in any 30 days, and one per company in {cooldown} days" in README
    assert f"score {rules.specimen.exceptional:g} or more" in README
    assert f"a grade of {rules.finalists.min_grade:g} and two strong layers" in README
    assert f"a grade of {rules.strike.min_grade:g}, three strong layers" in README
    assert f"first {rules.shadow.days} days" in README
    assert "after 30, 90, 180 and 365 days" in README
    assert rules.ledger.grade_after_days == [30, 90, 180, 365]
    assert (rules.alerts.max_per_day, rules.alerts.max_per_30_days) == (1, 2)
    assert (rules.finalists.min_strong_layers, rules.strike.min_strong_layers) == (2, 3)
    assert len(ACID) == WORDS["fourteen"]
    assert "Fourteen tests" in README


def test_every_local_link_leads_somewhere() -> None:
    links = re.findall(r'(?:\]\(|src="|srcset=")(?!https?:|#)([^)"]+)', README + DECISIONS)
    assert len(links) > 15
    assert not [link for link in links if not (ROOT / link).exists()]


def test_the_decisions_quote_the_thresholds_in_force() -> None:
    rules = load()
    weights = rules.composite.weights
    assert f"**Quality weighs most ({weights['quality']:g}).**" in DECISIONS
    assert f"**Conviction weighs least ({weights['conviction']:g}).**" in DECISIONS
    others = {weights[name] for name in ("value", "dislocation", "momentum")}
    assert others == {20}
    assert f"**The bar is {rules.strike.min_grade:g}, with three strong layers.**" in DECISIONS
    assert f"Two perfect layers earn at most {weights['quality'] + 20:g}" in DECISIONS
    assert f"at least {rules.shadow.min_healthy_share:.0%} of its scheduled runs" in DECISIONS
    assert f"counts as {rules.acid.unreported_interest_rate:.0%} of its debt" in DECISIONS
    assert f"The distance shown in the chart, {rules.backtest.headline_days} days" in DECISIONS
    for heading in re.findall(r"^## (.+)$", DECISIONS, re.M):
        anchor = re.sub(r"[^\w -]", "", heading).lower().replace(" ", "-")
        assert f"(#{anchor})" in DECISIONS


def test_the_nameplate_shows_a_perfect_core_and_the_strike_bar() -> None:
    rules = load()
    assert perfect_core(rules).recovered == 100
    for shape in (BANNER, NARROW, CARD):
        drawn = nameplate(rules, shape)
        assert drawn == nameplate(rules, shape)
        assert "rejects almost everything" in drawn
        assert drawn.count('fill="#dba11f"') == 5 * rules.specimen.max_veins


def test_the_flowsheet_fits_its_plate_and_quotes_the_rules() -> None:
    rules = load()
    for sheet in (wide(), narrow()):
        assert not overflows(rules, sheet, len(ACID))
        assert overflows(rules, sheet, 10**12)  # The check itself notices words that are too long.
        for card in sheet.cards:
            assert min(card.x, card.y) >= 30
            assert card.x + card.w <= sheet.width - 30
            assert card.y + card.h <= sheet.height - 30
        assert flowsheet(rules, sheet, len(ACID)) == flowsheet(rules, sheet, len(ACID))
    shown = re.search(r'flowsheet.svg" width="100%" alt="([^"]+)"', README)
    assert shown
    assert f"{len(ACID)} ways to fail" in shown[1]
    assert f"{rules.strike.min_grade:g} of 100" in shown[1]
