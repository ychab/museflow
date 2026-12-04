from abc import ABC
from abc import abstractmethod


class UserNotifierPort(ABC):
    """Tells a user what happened to their account, or hands them a link: the use case picks the message, the
    adapter writes it.
    """

    @abstractmethod
    async def send_registration_link(self, recipient: str, token: str) -> None:
        """Sends the link that creates the account of this address.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_registration_notice(self, recipient: str) -> None:
        """Tells the owner of an account that someone tried to register with their address.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_password_reset_link(self, recipient: str, token: str) -> None:
        """Sends the link that lets the owner of an account choose a new password.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_password_reset_notice(self, recipient: str) -> None:
        """Tells the owner of an address with no account that someone asked to reset its password.

        Raises:
            EmailSendError: If the message could not be sent.
        """

    @abstractmethod
    async def send_password_change_notice(self, recipient: str) -> None:
        """Tells the owner of an account that its password changed.

        Raises:
            EmailSendError: If the message could not be sent.
        """
