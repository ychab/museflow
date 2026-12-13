from pydantic import HttpUrl

from museflow.application.ports.email import EmailSenderPort
from museflow.application.ports.notifier import UserNotifierPort
from museflow.domain.enums import Locale
from museflow.infrastructure.adapters.email.templates import EMAIL_CHANGE_ATTEMPT_NOTICE
from museflow.infrastructure.adapters.email.templates import EMAIL_CHANGE_LINK
from museflow.infrastructure.adapters.email.templates import EMAIL_CHANGE_NOTICE
from museflow.infrastructure.adapters.email.templates import PASSWORD_CHANGE_NOTICE
from museflow.infrastructure.adapters.email.templates import PASSWORD_RESET_LINK
from museflow.infrastructure.adapters.email.templates import REGISTRATION_LINK
from museflow.infrastructure.adapters.email.templates import REGISTRATION_NOTICE
from museflow.infrastructure.adapters.email.templates import EmailTemplate


class EmailUserNotifier(UserNotifierPort):
    """Writes the messages to the users as plain text emails, whose links open the pages of the web client.

    Plain text on purpose: the app has no web client of its own yet nor a brand to dress an HTML email with, and it
    serves a handful of users. A product open to the public would send an HTML version along with the text.
    """

    def __init__(self, email_sender: EmailSenderPort, web_base_url: HttpUrl, decoy_recipient: str) -> None:
        self._email_sender = email_sender
        self._web_base_url = str(web_base_url).rstrip("/")
        self._decoy_recipient = decoy_recipient

    async def send_registration_link(self, recipient: str, token: str, locale: Locale) -> None:
        # The secret in the fragment, never sent to a server: in the query, it would reach the access logs of the web
        # client and the Referer of what its page loads, while the link stays valid until the password is chosen
        link = f"{self._web_base_url}/register/confirm#token={token}"
        await self._send(recipient, REGISTRATION_LINK[locale], link=link)

    async def send_registration_notice(self, recipient: str, locale: Locale) -> None:
        await self._send(recipient, REGISTRATION_NOTICE[locale])

    async def send_password_reset_link(self, recipient: str, token: str, locale: Locale) -> None:
        # In the fragment, as the registration link: it hands the account over until it is used or expires
        link = f"{self._web_base_url}/password/reset/confirm#token={token}"
        await self._send(recipient, PASSWORD_RESET_LINK[locale], link=link)

    async def send_password_reset_decoy(self) -> None:
        # Not the address typed: this mailbox would collect the addresses of strangers. In English: no user reads it
        await self._email_sender.send(
            self._decoy_recipient,
            "MuseFlow: a password reset for an address with no account",
            "A password reset was asked for an address with no account. This email does the work of a reset link, so\n"
            "that the answer reveals no account; nothing to do.\n",
        )

    async def send_password_change_notice(self, recipient: str, locale: Locale) -> None:
        await self._send(recipient, PASSWORD_CHANGE_NOTICE[locale])

    async def send_email_change_link(self, recipient: str, token: str, locale: Locale) -> None:
        # In the fragment, as the registration link
        link = f"{self._web_base_url}/email/confirm#token={token}"
        await self._send(recipient, EMAIL_CHANGE_LINK[locale], link=link)

    async def send_email_change_attempt_notice(self, recipient: str, locale: Locale) -> None:
        await self._send(recipient, EMAIL_CHANGE_ATTEMPT_NOTICE[locale])

    async def send_email_change_notice(self, recipient: str, locale: Locale) -> None:
        # The new address stays out of the text: whoever reads this mailbox may no longer be the owner
        await self._send(recipient, EMAIL_CHANGE_NOTICE[locale])

    async def _send(self, recipient: str, template: EmailTemplate, link: str = "") -> None:
        await self._email_sender.send(recipient, template.subject, template.body.format(link=link))
