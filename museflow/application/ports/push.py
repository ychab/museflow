from abc import ABC
from abc import abstractmethod

from museflow.domain.entities.user import UserPushSubscription


class PushNotificationSenderPort(ABC):
    """Pushes a notification to one device, which shows it even with the app closed."""

    @abstractmethod
    async def send(self, subscription: UserPushSubscription, payload: dict[str, str]) -> None:
        """Returns once the push service took the notification, which it delivers when the device is reachable.

        Raises:
            PushSubscriptionGoneError: If the push service no longer knows the subscription: delete it.
            PushSendError: If the push service is unreachable, too slow, not allowed or refuses the notification.
        """
