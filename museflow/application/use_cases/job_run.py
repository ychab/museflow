import logging
import uuid
from typing import Any

from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.job_notification import JobNotificationService
from museflow.application.services.job_progress import JobProgressService
from museflow.domain.entities.job import Job
from museflow.domain.value_objects.job import JobError

logger = logging.getLogger(__name__)


class RunJobUseCase:
    """The life of a job in a worker: started, then finished with its result or failed with its error.

    The task runs the use case of its kind between `start` and `finish`, each step in its own transaction: the work
    commits its own checkpoints, and a worker dying in between leaves the job running, for its redelivered message to
    resume. The user is notified of the end this attempt gave the job, never of one given elsewhere.
    """

    def __init__(
        self,
        user_id: uuid.UUID,
        job_id: uuid.UUID,
        uow: UnitOfWorkPort,
        push_sender: PushNotificationSenderPort | None,
        job_progress_cache: JobProgressCachePort,
    ) -> None:
        self._user_id = user_id
        self._job_id = job_id
        self._uow = uow
        self._notification = JobNotificationService(uow, push_sender)
        self._progress = JobProgressService(job_progress_cache)

    async def start(self, resumed: bool) -> Job | None:
        """Moves the job to running.

        Args:
            resumed: The message comes back after the attempt running the job died (redelivered, or retried).

        Returns:
            The running job, or None if the task must not run it: unknown, finished, or running elsewhere (a
            duplicate message).
        """
        async with self._uow as uow:
            job = await uow.jobs.start(self._user_id, self._job_id, resumed=resumed)

        if job is None:
            logger.info(f"Job {self._job_id} not started: unknown, finished or running elsewhere")
            return None

        if resumed:
            await self._progress.clear(self._job_id)

        return job

    async def heartbeat(self) -> bool:
        """Records that this attempt still runs the job, for the sweeper.

        Returns:
            False if the job no longer runs (failed by the sweeper): the attempt must stop.
        """
        async with self._uow as uow:
            running = await uow.jobs.heartbeat(self._user_id, self._job_id)

        return running

    async def finish(self, result: dict[str, Any] | None) -> Job | None:
        """Moves the job to done.

        Returns:
            The ended job, or None if it was ended elsewhere.
        """
        async with self._uow as uow:
            job = await uow.jobs.finish(self._user_id, self._job_id, result)

        if job is None:
            self._warn_not_running("finished")
            return None

        logger.info(f"Job {self._job_id} done", extra={"job_id": str(self._job_id)})
        await self._notification.notify(job)
        return job

    async def fail(self, error: JobError) -> Job | None:
        """Moves the job to failed.

        Returns:
            The ended job, or None if it was ended elsewhere.
        """
        async with self._uow as uow:
            job = await uow.jobs.fail(self._user_id, self._job_id, error)

        if job is None:
            self._warn_not_running("failed")
            return None

        await self._notification.notify(job)
        return job

    def _warn_not_running(self, outcome: str) -> None:
        # Another attempt ran the job too (its worker lost the broker but went on) and ended it first
        logger.warning(
            f"Job {self._job_id} not {outcome}: no longer running, ended elsewhere",
            extra={"job_id": str(self._job_id)},
        )
