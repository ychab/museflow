import asyncio
import logging
from datetime import UTC
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime
from email.utils import make_msgid

from pydantic import NameEmail
from pydantic import SecretStr

import aiosmtplib

from museflow.application.ports.email import EmailSenderPort
from museflow.domain.exceptions import EmailSendError
from museflow.infrastructure.types import SmtpSecurity

logger = logging.getLogger(__name__)


class SmtpEmailSender(EmailSenderPort):
    """Hands each email to an SMTP relay, on a connection of its own: emails are rare (a registration, a reset), a
    pool would idle."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        security: SmtpSecurity,
        username: str | None,
        password: SecretStr | None,
        sender: NameEmail,
        timeout: float,
    ) -> None:
        self._host = host
        self._port = port
        self._security = security
        self._username = username
        self._password = password
        self._sender = sender
        self._timeout = timeout

    async def send(self, recipient: str, subject: str, body: str) -> None:
        # The standard library refuses a line break in a header: no header can be injected through the recipient
        message = EmailMessage()
        message["From"] = str(self._sender)
        message["To"] = recipient
        message["Subject"] = subject
        # Not every relay adds them, and spam filters distrust an email without them
        message["Date"] = format_datetime(datetime.now(UTC))
        message["Message-ID"] = make_msgid(domain=self._sender.email.rpartition("@")[2])
        message.set_content(body)

        try:
            # aiosmtplib's timeout bounds each step of the exchange, this one the whole of it
            async with asyncio.timeout(self._timeout):
                await aiosmtplib.send(
                    message,
                    # Never read from the To header, which may name several addresses
                    recipients=[recipient],
                    hostname=self._host,
                    port=self._port,
                    username=self._username,
                    password=self._password.get_secret_value() if self._password is not None else None,
                    use_tls=self._security == "tls",
                    # Never None, aiosmtplib's default: it would encrypt only if the server offers it, in clear
                    # otherwise
                    start_tls=self._security == "starttls",
                    timeout=self._timeout,
                )
        except (aiosmtplib.SMTPException, OSError) as e:
            # The type only, and no cause chained: the server's reply quotes the recipient's address, never logged
            logger.warning(f"Email not sent: {type(e).__name__}")
            raise EmailSendError("The email server did not take the email") from None
