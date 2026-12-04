from pydantic import HttpUrl

from museflow.application.ports.email import EmailSenderPort
from museflow.application.ports.notifier import UserNotifierPort


class EmailUserNotifier(UserNotifierPort):
    """Writes the messages to the users as plain text emails, whose links open the pages of the web client.

    Plain text on purpose: the app has no web client of its own yet nor a brand to dress an HTML email with, and it
    serves a handful of users. A product open to the public would send an HTML version along with the text.
    """

    def __init__(self, email_sender: EmailSenderPort, web_base_url: HttpUrl, decoy_recipient: str) -> None:
        self._email_sender = email_sender
        self._web_base_url = str(web_base_url).rstrip("/")
        self._decoy_recipient = decoy_recipient

    async def send_registration_link(self, recipient: str, token: str) -> None:
        # The secret in the fragment, never sent to a server: in the query, it would reach the access logs of the web
        # client and the Referer of what its page loads, while the link stays valid until the password is chosen
        link = f"{self._web_base_url}/register/confirm#token={token}"
        await self._email_sender.send(
            recipient,
            "Confirm your email to create your MuseFlow account",
            "Hello,\n\n"
            "Open this link to create your MuseFlow account and choose its password:\n\n"
            f"{link}\n\n"
            "The link works only once, and expires soon. If you did not ask for an account, ignore this email: none is\n"
            "created.\n",
        )

    async def send_registration_notice(self, recipient: str) -> None:
        await self._email_sender.send(
            recipient,
            "Someone tried to register with your email on MuseFlow",
            "Hello,\n\n"
            "Someone tried to create a MuseFlow account with your email, which already has one. If it was you, log "
            "in with your password instead.\n\n"
            "If it was not you, ignore this email: your account has not changed.\n",
        )

    async def send_password_reset_link(self, recipient: str, token: str) -> None:
        # In the fragment, as the registration link: it hands the account over until it is used or expires
        link = f"{self._web_base_url}/password/reset/confirm#token={token}"
        await self._email_sender.send(
            recipient,
            "Reset your MuseFlow password",
            "Hello,\n\n"
            "Open this link to choose a new password for your MuseFlow account:\n\n"
            f"{link}\n\n"
            "The link works only once, and expires within the hour. If you did not ask for it, ignore this email: your\n"
            "password has not changed.\n",
        )

    async def send_password_reset_decoy(self) -> None:
        # Not the address typed: this mailbox would collect the addresses of strangers
        await self._email_sender.send(
            self._decoy_recipient,
            "MuseFlow: a password reset for an address with no account",
            "A password reset was asked for an address with no account. This email does the work of a reset link, so\n"
            "that the answer reveals no account; nothing to do.\n",
        )

    async def send_password_change_notice(self, recipient: str) -> None:
        await self._email_sender.send(
            recipient,
            "Your MuseFlow password changed",
            "Hello,\n\n"
            "The password of your MuseFlow account just changed, and every other device was logged out.\n\n"
            "If it was not you, reset your password at once from the login page, then check the email of your\n"
            "account.\n",
        )

    async def send_email_change_link(self, recipient: str, token: str) -> None:
        # In the fragment, as the registration link
        link = f"{self._web_base_url}/email/confirm#token={token}"
        await self._email_sender.send(
            recipient,
            "Confirm the new email of your MuseFlow account",
            "Hello,\n\n"
            "Open this link to make this address the email of your MuseFlow account:\n\n"
            f"{link}\n\n"
            "The link works only once, and expires soon. If you did not ask for it, ignore this email: no account\n"
            "changes.\n",
        )

    async def send_email_change_attempt_notice(self, recipient: str) -> None:
        await self._email_sender.send(
            recipient,
            "Someone tried to use your email on a MuseFlow account",
            "Hello,\n\n"
            "Someone tried to change the email of a MuseFlow account to yours, which already has one.\n\n"
            "Ignore this email: your account has not changed.\n",
        )

    async def send_email_change_notice(self, recipient: str) -> None:
        # The new address stays out of the text: whoever reads this mailbox may no longer be the owner
        await self._email_sender.send(
            recipient,
            "The email of your MuseFlow account changed",
            "Hello,\n\n"
            "Your MuseFlow account no longer uses this address: its email just changed.\n\n"
            "If it was not you, someone knows your password: ask the administrator of your MuseFlow to restore your\n"
            "email.\n",
        )
