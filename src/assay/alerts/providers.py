"""Ways to send an email. Anything with a ``send`` method will do."""

from __future__ import annotations

import base64
import json
import re
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

from assay.alerts.email import Email
from assay.data.http import PoliteClient, ProviderError

RESEND_URL = "https://api.resend.com/emails"
#: Resend lets an account without a domain send from here, but only to its owner's own address.
RESEND_SENDER = "ASSAY <onboarding@resend.dev>"


class DeliveryError(RuntimeError):
    """The provider would not take the email. The message never contains an address."""


class EmailProvider(Protocol):
    name: str
    deduplicates: bool  # Whether resending with the same key is guaranteed not to arrive twice.

    def send(self, email: Email, to: str) -> str:
        """Hand the email over and return the provider's receipt."""
        ...


class Resend:
    """Resend's free plan: 100 emails a day, and repeats are recognised for 24 hours."""

    name = "Resend"
    deduplicates = True

    def __init__(
        self, api_key: str, *, sender: str = RESEND_SENDER, client: PoliteClient | None = None
    ) -> None:
        self._sender = sender
        self._client = client or PoliteClient(
            "Resend", headers={"Authorization": f"Bearer {api_key}"}, per_second=2
        )

    def send(self, email: Email, to: str) -> str:
        payload = {
            "from": self._sender,
            "to": [to],
            "subject": email.subject,
            "html": email.html,
            "text": email.text,
            "attachments": [
                {
                    "filename": image.file_name,
                    "content": base64.b64encode(image.png).decode(),
                    "content_id": image.content_id,
                }
                for image in email.images
            ],
        }
        try:
            response = self._client.request(
                "POST", RESEND_URL, json=payload, headers={"Idempotency-Key": email.key}
            )
        except ProviderError as error:
            reason = _reason(error)
            if error.status == 409 and reason == "invalid_idempotent_request":
                return "accepted earlier under the same key"
            hint = (
                ". Without your own domain, Resend only delivers to the address the account was "
                "opened with, so ALERT_EMAIL has to be exactly that one"
                if error.status == 403
                else ""
            )
            # Resend's own message can quote the recipient, so only its code is passed on.
            raise DeliveryError(f"{error} ({reason}){hint}") from None
        return str(response.json()["id"])


def _reason(error: ProviderError) -> str:
    """Resend's short error code, such as ``validation_error``."""
    try:
        name = str(json.loads(error.body).get("name", ""))
    except (ValueError, AttributeError):
        name = ""
    return name if re.fullmatch(r"[a-z_]{3,60}", name) else "no reason given"


def as_message(email: Email, sender: str, to: str) -> EmailMessage:
    """The email as a standard MIME message with its pictures inside."""
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, email.subject
    message["Message-ID"] = f"<{email.key}@assay.example>"
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    page = message.get_payload()[1]  # type: ignore[index]
    for image in email.images:
        page.add_related(  # type: ignore[union-attr]
            image.png, "image", "png", cid=f"<{image.content_id}>", filename=image.file_name
        )
    return message


class Smtp:
    """Any ordinary mail server, for example Gmail with an app password."""

    name = "SMTP"
    deduplicates = False

    def __init__(self, host: str, port: int, user: str, password: str, sender: str) -> None:
        self._host, self._port = host, port
        self._user, self._password = user, password
        self._sender = sender

    def send(self, email: Email, to: str) -> str:
        message = as_message(email, self._sender, to)
        try:
            with smtplib.SMTP(self._host, self._port, timeout=30) as server:
                server.starttls()
                server.login(self._user, self._password)
                server.send_message(message)
        except (smtplib.SMTPException, OSError) as error:
            raise DeliveryError(f"SMTP: {type(error).__name__}") from None
        return str(message["Message-ID"])


class Outfolder:
    """Writes emails to a folder instead of sending them, for trying things out."""

    name = "dry run"
    deduplicates = True

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def send(self, email: Email, to: str) -> str:
        self._folder.mkdir(parents=True, exist_ok=True)
        page = email.html
        for image in email.images:
            (self._folder / image.file_name).write_bytes(image.png)
            page = page.replace(f"cid:{image.content_id}", image.file_name)
        (self._folder / f"{email.key}.html").write_text(page, encoding="utf-8")
        (self._folder / f"{email.key}.txt").write_text(email.text, encoding="utf-8")
        message = as_message(email, "ASSAY <assay@example.com>", to)
        (self._folder / f"{email.key}.eml").write_bytes(bytes(message))
        return f"written to {self._folder.name}"
