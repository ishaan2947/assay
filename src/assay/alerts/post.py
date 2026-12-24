"""The post room: sends whatever the outbox holds, and nothing else."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from assay.alerts.email import compose
from assay.alerts.polish import Editor
from assay.alerts.providers import DeliveryError, EmailProvider
from assay.config import Config
from assay.data.prices import PriceProvider
from assay.ops.state import State
from assay.record import Specimen

log = logging.getLogger(__name__)


def _specimen_for(state: State, ticker: str, strike_id: str) -> Specimen:
    """The latest page about a struck stock, which is the one the alert should describe."""
    pages = [s for s in state.specimens.values() if s.ticker == ticker and s.struck]
    return max(pages, key=lambda s: s.session) if pages else state.specimens[strike_id]


def send_waiting(
    state: State,
    config: Config,
    prices: PriceProvider,
    provider: EmailProvider,
    to: str,
    site: str,
    clock: Callable[[], datetime],
    checkpoint: Callable[[], None] = lambda: None,
    editor: Editor | None = None,
) -> int:
    """Send every alert it is safe to send, saving a receipt after each. Returns how many went.

    ``checkpoint`` is called once the intent to send has been written down and before the email
    leaves, so that a crash in between can never lead to a second copy.
    """
    letters = state.outbox.deliverable(clock(), provider_deduplicates=provider.deduplicates)
    state.save()  # Letters that were abandoned as unsafe are recorded even if nothing is sent.
    sent = 0
    for letter in letters:
        specimen = _specimen_for(state, letter.ticker, letter.strike_id)
        price = prices.closes([letter.ticker], letter.session).get(letter.ticker)
        if price is None:
            raise DeliveryError(f"no closing price for {letter.ticker} on {letter.session}")
        email = compose(
            specimen, price=price, on=letter.session, config=config, site=site,
            key=letter.key, editor=editor,
        )  # fmt: skip
        state.outbox.settle(letter, "attempted", clock())
        state.save()
        checkpoint()
        receipt = provider.send(email, to)
        state.outbox.settle(letter, "sent", clock(), receipt)
        state.save()
        log.info("%s: alert accepted by %s", letter.ticker, provider.name)
        sent += 1
    return sent
