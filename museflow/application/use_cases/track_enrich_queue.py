import logging
from datetime import UTC
from datetime import datetime

from museflow.application.inputs.enrich import EnrichTracksJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.llm_budget import LLMBudgetService
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.types import LLMBudgetAmounts

logger = logging.getLogger(__name__)


async def queue_track_enrichment(
    user: User,
    job_in: EnrichTracksJobInput,
    default_budgets: LLMBudgetAmounts,
    uow: UnitOfWorkPort,
) -> Job:
    """Records the job that enriches the user's tracks, for a worker to run.

    The tracks are not read: a job with nothing to enrich is done at once, which costs a message and spares a second
    path that would race with the worker anyway. A reset clears their fields with the job, in its transaction: refused,
    the job leaves the tags as they were; queued, it resumes from the tracks still empty, so the reset is paid once.
    Accepted risk: a job the budget stops between two batches leaves the tracks it did not reach empty until a job
    after the period.

    Raises:
        LLMBudgetExceededError: If the user spent their LLM budget of a period: nothing is queued.
        JobAlreadyActiveError: If an enrichment is already pending or running for the user.
    """
    async with uow:
        await LLMBudgetService(uow).check(user.id, default_budgets, now=datetime.now(UTC))

        job = await uow.jobs.create(
            Job(
                user_id=user.id,
                kind=JobKind.TRACK_ENRICH,
                input=job_in.model_dump(mode="json"),
            )
        )

        # After the insert: a job already active fails it before the whole library is written
        reset_count = await uow.tracks.reset_enrichment(user.id, job_in.fields) if job_in.reset else 0

    logger.info(
        f"Enrichment queued: job {job.id}, {reset_count} track(s) reset",
        extra={"job_id": str(job.id), "user_id": str(user.id), "reset_count": reset_count},
    )
    return job
