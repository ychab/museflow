from abc import ABC
from abc import abstractmethod

from museflow.domain.enums import Locale


class UserNotifierPort(ABC):
    """Tells a user what happened to their account, or hands them a link: the use case picks the message and its
    language, the adapter writes it.
    """

    @abstractmethod
    async def send_registration_link(self, recipient: str, token: str, locale: Locale) -> None:
        """Sends the link that creates the account of this address.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_registration_notice(self, recipient: str, locale: Locale) -> None:
        """Tells the owner of an account that someone tried to register with their address.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_registration_decoy(self) -> None:
        """Answers a registration asked for an address that may not register with the same work as a link, sent to a
        mailbox of the app's own, as `send_password_reset_decoy`.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_password_reset_link(self, recipient: str, token: str, locale: Locale) -> None:
        """Sends the link that lets the owner of an account choose a new password.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_password_reset_decoy(self) -> None:
        """Answers a reset asked for an address with no account with the same work as a link, sent to a mailbox of
        the app's own rather than to the address, which may not exist: a bounce would weigh on the reputation of the
        sender, and the owner of an address with no account has nothing to learn.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_password_change_notice(self, recipient: str, locale: Locale) -> None:
        """Tells the owner of an account that its password changed.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_email_change_link(self, recipient: str, token: str, locale: Locale) -> None:
        """Sends the link that makes this address the email of the account that asked for it.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_email_change_attempt_notice(self, recipient: str, locale: Locale) -> None:
        """Tells the owner of an account that someone tried to move another account to their address.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_email_change_decoy(self) -> None:
        """Answers a change asked for an address that may not register with the same work as a link, sent to a
        mailbox of the app's own, as `send_registration_decoy`.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_email_change_notice(self, recipient: str, locale: Locale) -> None:
        """Tells the former address of an account that its email changed.

        Raises:
            EmailSendError: If the message could not be sent.
        """
