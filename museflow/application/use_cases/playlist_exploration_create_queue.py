import logging
from datetime import UTC
from datetime import datetime

from museflow.application.inputs.explore import CreateExplorationPlaylistJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.llm_budget import LLMBudgetService
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TrackLibraryEmptyError
from museflow.domain.types import LLMBudgetAmounts

logger = logging.getLogger(__name__)


async def queue_playlist_exploration_create(
    user: User,
    job_in: CreateExplorationPlaylistJobInput,
    default_budgets: LLMBudgetAmounts,
    uow: UnitOfWorkPort,
) -> Job:
    """Records the job that creates an exploration playlist, for a worker to run.

    The checks are not atomic: a provider disconnected or tracks purged right after fail the job instead.

    Raises:
        LLMBudgetExceededError: If the user spent their LLM budget of a period: nothing is queued.
        ProviderAuthTokenNotFoundError: If the user never connected the provider.
        TrackLibraryEmptyError: If the user has no track to start from.
        JobAlreadyActiveError: If an exploration is already pending or running for the user.
    """
    async with uow:
        await LLMBudgetService(uow).check(user.id, default_budgets, now=datetime.now(UTC))

        if await uow.auth_tokens.get(user_id=user.id, provider=job_in.provider) is None:
            raise ProviderAuthTokenNotFoundError(f"No {job_in.provider} auth token found.")

        if not await uow.tracks.get_list(user_id=user.id, limit=1):
            raise TrackLibraryEmptyError("No track to explore from")

        job = await uow.jobs.create(
            Job(
                user_id=user.id,
                kind=JobKind.PLAYLIST_EXPLORATION_CREATE,
                input=job_in.model_dump(mode="json"),
            )
        )

    logger.info(
        f"Exploration playlist queued: job {job.id}",
        extra={"job_id": str(job.id), "user_id": str(user.id)},
    )
    return job
