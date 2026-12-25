import logging
from datetime import timedelta

from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.job_notification import JobNotificationService
from museflow.domain.entities.job import Job
from museflow.domain.enums import JobErrorCode
from museflow.domain.value_objects.job import JobError

logger = logging.getLogger(__name__)


async def fail_stalled_jobs(
    stalled_after: timedelta,
    uow: UnitOfWorkPort,
    push_sender: PushNotificationSenderPort | None,
) -> list[Job]:
    """Fails the running jobs with no heartbeat for `stalled_after`: their process died on every try, or their last try
    could not reach the database to fail them. Their kind can be started again,
    and their users are notified.

    Accepted risk: a retry that waits longer than `stalled_after` in a busy queue is failed too. Its next try finds the
    job failed and drops it; the user starts another, which resumes from what the first one saved.

    Returns:
        The jobs failed.
    """
    async with uow:
        jobs = await uow.jobs.fail_stalled(stalled_after, error=JobError(code=JobErrorCode.STALLED))

    notification = JobNotificationService(uow, push_sender)

    for job in jobs:
        logger.warning(
            f"Job {job.id} failed: no heartbeat for {stalled_after}",
            extra={"job_id": str(job.id), "kind": job.kind},
        )
        await notification.notify(job)

    return jobs
