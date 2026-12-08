from abc import ABC
from abc import abstractmethod


class EmailSenderPort(ABC):
    """Sends the emails of the application: plain text, one recipient each."""

    @abstractmethod
    async def send(self, recipient: str, subject: str, body: str) -> None:
        """Returns once the email server took the email.

        Raises:
            EmailSendError: If the server is unreachable, too slow or refuses the email.
        """
