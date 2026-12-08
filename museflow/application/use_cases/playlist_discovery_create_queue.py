import logging
from datetime import UTC
from datetime import datetime

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.llm_budget import LLMBudgetService
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.domain.types import LLMBudgetAmounts

logger = logging.getLogger(__name__)


async def queue_playlist_discovery_create(
    user: User,
    job_in: CreateDiscoveryPlaylistJobInput,
    default_budgets: LLMBudgetAmounts,
    uow: UnitOfWorkPort,
) -> Job:
    """Records the job that creates a discovery playlist, for a worker to run.

    The job keeps the name of the profile checked: a profile built meanwhile does not become the latest one under it.
    The checks are not atomic: a profile deleted or a provider disconnected right after fails the job instead.

    Raises:
        LLMBudgetExceededError: If the user spent their LLM budget of a period: nothing is queued.
        ProviderAuthTokenNotFoundError: If the user never connected the provider.
        TasteProfileNotFoundError: If no profile has the name, or the user has none.
        TasteProfileStatusNotReadyError: If the profile is still building.
        JobAlreadyActiveError: If a discovery is already pending or running for the user.
    """
    async with uow:
        await LLMBudgetService(uow).check(user.id, default_budgets, now=datetime.now(UTC))

        if await uow.auth_tokens.get(user_id=user.id, provider=job_in.provider) is None:
            raise ProviderAuthTokenNotFoundError(f"No {job_in.provider} auth token found.")

        if job_in.profile_name is not None:
            profile = await uow.taste_profiles.get(user_id=user.id, name=job_in.profile_name)
        else:
            profile = await uow.taste_profiles.get_latest(user_id=user.id)

        if profile is None:
            raise TasteProfileNotFoundError()
        elif profile.status == TasteProfileStatus.BUILDING:
            raise TasteProfileStatusNotReadyError()

        job = await uow.jobs.create(
            Job(
                user_id=user.id,
                kind=JobKind.PLAYLIST_DISCOVERY_CREATE,
                input=job_in.model_copy(update={"profile_name": profile.name}).model_dump(mode="json"),
            )
        )

    logger.info(
        f"Discovery playlist queued: job {job.id}",
        extra={"job_id": str(job.id), "user_id": str(user.id)},
    )
    return job
