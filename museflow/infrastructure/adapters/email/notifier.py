from pydantic import HttpUrl

from museflow.application.ports.email import EmailSenderPort
from museflow.application.ports.notifier import UserNotifierPort


class EmailUserNotifier(UserNotifierPort):
    """Writes the messages to the users as plain text emails, whose links open the pages of the web client.

    Plain text on purpose: the app has no web client of its own yet nor a brand to dress an HTML email with, and it
    serves a handful of users. A product open to the public would send an HTML version along with the text.
    """

    def __init__(self, email_sender: EmailSenderPort, web_base_url: HttpUrl) -> None:
        self._email_sender = email_sender
        self._web_base_url = str(web_base_url).rstrip("/")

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
