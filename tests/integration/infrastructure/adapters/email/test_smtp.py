import logging
import os
import uuid

import httpx

from pydantic import NameEmail

import pytest

from museflow.application.ports.email import EmailSenderPort
from museflow.domain.exceptions import EmailSendError
from museflow.infrastructure.adapters.email.smtp import SmtpEmailSender
from museflow.infrastructure.config.settings.smtp import smtp_settings
from museflow.infrastructure.entrypoints.wiring import Wiring


class TestSmtpEmailSender:
    @pytest.fixture
    def email_sender(self, wiring: Wiring) -> EmailSenderPort:
        return wiring.build_email_sender()

    @pytest.fixture
    def recipient(self) -> str:
        """An address of the test's own: the test processes share one Mailpit, and each finds its email by it."""
        return f"{uuid.uuid4()}@example.com"

    async def test__nominal(self, email_sender: EmailSenderPort, recipient: str) -> None:
        await email_sender.send(recipient, "Confirm your email", "Open this link: https://app.example.com/confirm")

        async with httpx.AsyncClient(base_url=os.environ["MAILPIT_API_URL"]) as client:
            search_response = await client.get("/api/v1/search", params={"query": f'to:"{recipient}"'})
            messages = search_response.json()["messages"]
            message_response = await client.get(f"/api/v1/message/{messages[0]['ID']}")
        message = message_response.json()

        assert len(messages) == 1
        assert message["From"] == {"Name": smtp_settings.FROM.name, "Address": smtp_settings.FROM.email}
        assert message["To"] == [{"Name": "", "Address": recipient}]
        assert message["Subject"] == "Confirm your email"
        # SMTP ends every line with CRLF
        assert message["Text"] == "Open this link: https://app.example.com/confirm\r\n"

    async def test__unreachable(self, recipient: str, caplog: pytest.LogCaptureFixture) -> None:
        # Nothing listens on port 1: the connection is refused at once
        email_sender = SmtpEmailSender(
            host="127.0.0.1",
            port=1,
            security="none",
            username=None,
            password=None,
            sender=NameEmail(name="MuseFlow", email="noreply@example.com"),
            timeout=1.0,
        )

        with caplog.at_level(logging.WARNING), pytest.raises(EmailSendError):
            await email_sender.send(recipient, "Confirm your email", "Open this link")

        assert caplog.records[-1].getMessage() == "Email not sent: SMTPConnectError"
        assert caplog.records[-1].levelname == "WARNING"
