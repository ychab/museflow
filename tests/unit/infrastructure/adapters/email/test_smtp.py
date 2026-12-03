import logging
from collections.abc import Iterator
from unittest import mock

from pydantic import NameEmail
from pydantic import SecretStr

import aiosmtplib
import pytest

from museflow.domain.exceptions import EmailSendError
from museflow.infrastructure.adapters.email.smtp import SmtpEmailSender
from museflow.infrastructure.types import SmtpSecurity


class TestSmtpEmailSender:
    TARGET_PATH = "museflow.infrastructure.adapters.email.smtp"

    @pytest.fixture
    def mock_send(self) -> Iterator[mock.AsyncMock]:
        with mock.patch(f"{self.TARGET_PATH}.aiosmtplib.send", new_callable=mock.AsyncMock) as patched:
            yield patched

    @pytest.fixture
    def email_sender(self, request: pytest.FixtureRequest) -> SmtpEmailSender:
        security: SmtpSecurity = getattr(request, "param", "starttls")
        return SmtpEmailSender(
            host="smtp.example.com",
            port=587,
            security=security,
            username="noreply@example.com",
            password=SecretStr("app-password"),
            sender=NameEmail(name="MuseFlow", email="noreply@example.com"),
            timeout=10.0,
        )

    @pytest.mark.parametrize(
        ("email_sender", "use_tls", "start_tls"),
        [("none", False, False), ("starttls", False, True), ("tls", True, False)],
        ids=["none", "starttls", "tls"],
        indirect=["email_sender"],
    )
    async def test__security(
        self,
        email_sender: SmtpEmailSender,
        use_tls: bool,
        start_tls: bool,
        mock_send: mock.AsyncMock,
    ) -> None:
        await email_sender.send("jane@example.com", "Confirm your email", "Open this link")

        assert mock_send.await_args is not None
        assert mock_send.await_args.kwargs["use_tls"] is use_tls
        assert mock_send.await_args.kwargs["start_tls"] is start_tls
        assert mock_send.await_args.kwargs["password"] == "app-password"

    async def test__recipients(self, email_sender: SmtpEmailSender, mock_send: mock.AsyncMock) -> None:
        await email_sender.send("jane@example.com, eve@example.com", "Confirm your email", "Open this link")

        assert mock_send.await_args is not None
        assert mock_send.await_args.kwargs["recipients"] == ["jane@example.com, eve@example.com"]

    @pytest.mark.parametrize(
        "error",
        [
            aiosmtplib.SMTPRecipientsRefused(
                [aiosmtplib.SMTPRecipientRefused(550, "No such user", "jane@example.com")]
            ),
            aiosmtplib.SMTPReadTimeoutError("Timed out waiting for server response"),
        ],
        ids=["refused", "timeout"],
    )
    async def test__not_sent(
        self,
        email_sender: SmtpEmailSender,
        error: Exception,
        mock_send: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_send.side_effect = error

        with caplog.at_level(logging.WARNING), pytest.raises(EmailSendError) as exc_info:
            await email_sender.send("jane@example.com", "Confirm your email", "Open this link")

        assert caplog.records[-1].getMessage() == f"Email not sent: {type(error).__name__}"
        assert "jane@example.com" not in caplog.text
        # Nothing chained either, which a traceback would print
        assert exc_info.value.__cause__ is None
        assert exc_info.value.__suppress_context__

    async def test__recipient__line_break(self, email_sender: SmtpEmailSender, mock_send: mock.AsyncMock) -> None:
        with pytest.raises(ValueError, match="linefeed or carriage return"):
            await email_sender.send("jane@example.com\r\nBcc: eve@example.com", "Confirm your email", "Open this link")

        mock_send.assert_not_awaited()
