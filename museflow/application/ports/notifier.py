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
