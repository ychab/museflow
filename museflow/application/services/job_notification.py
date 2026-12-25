import asyncio
import logging
from typing import Final

from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.job import Job
from museflow.domain.exceptions import PushSendError
from museflow.domain.exceptions import PushSubscriptionGoneError

logger = logging.getLogger(__name__)


class JobNotificationService:
    """Tells a user that their job ended, on each of their devices."""

    # Far more than a user has: nothing caps their sessions, and each device takes a connection of its own at once
    _MAX_DEVICES: Final[int] = 20

    def __init__(self, uow: UnitOfWorkPort, push_sender: PushNotificationSenderPort | None) -> None:
        """`push_sender`: None when the push is not configured, nothing is sent."""
        self._uow = uow
        self._push_sender = push_sender

    async def notify(self, job: Job) -> None:
        """Pushes the end of a job: call it once that end is committed, outside any `uow` block. Never raises.

        Accepted risk: a worker dying between that commit and the push loses the notification; the job stays right.
        """
        if self._push_sender is None:
            return

        try:
            async with self._uow as uow:
                subscriptions = await uow.user_push_subscriptions.get_list(job.user_id, limit=self._MAX_DEVICES)

            # The client writes the text, in its language
            payload = {"kind": job.kind.value, "job_id": str(job.id), "status": job.status.value}
            # Each error kept apart: a device that fails holds back none of the others
            results = await asyncio.gather(
                *(self._push_sender.send(subscription, payload) for subscription in subscriptions),
                return_exceptions=True,
            )

            for subscription, result in zip(subscriptions, results, strict=True):
                if isinstance(result, PushSubscriptionGoneError):
                    # One block each: several rows locked at once could deadlock with the end of the user's sessions
                    async with self._uow as uow:
                        await uow.user_push_subscriptions.delete_by_endpoint(subscription.endpoint)

                elif isinstance(result, BaseException):
                    logger.warning(
                        f"Job {job.id} not notified on a device: {result}",
                        extra={"job_id": str(job.id), "subscription_id": str(subscription.id)},
                        exc_info=None if isinstance(result, PushSendError) else result,
                    )
        except Exception:
            # Whatever failed, the job ended: an error raised from here would have its task retried or dead-lettered
            logger.exception(f"Job {job.id} not notified", extra={"job_id": str(job.id)})
