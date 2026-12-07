import logging
from datetime import UTC
from datetime import datetime

from museflow.application.inputs.taste import BuildTasteProfileJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.llm_budget import LLMBudgetService
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.exceptions import TasteProfileAlreadyExistsError
from museflow.domain.exceptions import TasteProfileBuildInProgressError
from museflow.domain.exceptions import TasteProfileNoSeedError
from museflow.domain.exceptions import TasteProfileRatedOnlyMismatchError
from museflow.domain.types import LLMBudgetAmounts

logger = logging.getLogger(__name__)


async def queue_taste_profile_build(
    user: User,
    job_in: BuildTasteProfileJobInput,
    default_budgets: LLMBudgetAmounts,
    uow: UnitOfWorkPort,
) -> Job:
    """Records the job that builds the taste profile, for a worker to run.

    A profile still building (paused, or its job failed) is resumed from its checkpoint by the job.

    Raises:
        LLMBudgetExceededError: If the user spent their LLM budget of a period: nothing is queued.
        TasteProfileAlreadyExistsError: If a finished profile holds the name: delete it first to build it again.
        TasteProfileRatedOnlyMismatchError: If the profile still building was started with another `rated_only`.
        TasteProfileBuildInProgressError: If a build outside any job (the CLI) holds the profile. Not atomic: a build
            starting right after fails the job at its claim instead.
        TasteProfileNoSeedError: If a new profile would have no played track to start from (rated, with
            `rated_only`). Not atomic: tracks purged right after fail the job instead.
        JobAlreadyActiveError: If a build is already pending or running for the user, whatever its profile.
    """
    async with uow:
        await LLMBudgetService(uow).check(user.id, default_budgets, now=datetime.now(UTC))

        taste_profile = await uow.taste_profiles.get(user_id=user.id, name=job_in.name)
        if taste_profile is not None and taste_profile.status == TasteProfileStatus.FINISHED:
            raise TasteProfileAlreadyExistsError(f"Taste profile '{job_in.name}' is already built: delete it first")
        if taste_profile is not None and taste_profile.rated_only != job_in.rated_only:
            raise TasteProfileRatedOnlyMismatchError(
                f"Taste profile '{job_in.name}' was started with rated_only={taste_profile.rated_only}: send the same, "
                f"or delete it to start again"
            )

        if await uow.taste_builds.is_held(user_id=user.id, name=job_in.name):
            raise TasteProfileBuildInProgressError(
                f"A build of taste profile '{job_in.name}' is running: wait for it to end"
            )

        # Only for a new profile: a resumed one reads back the periods of its checkpoint, whatever the plays now
        if taste_profile is None:
            min_score = 0 if job_in.rated_only else None
            if not await uow.track_plays.count_played_tracks(user_id=user.id, min_score=min_score):
                raise TasteProfileNoSeedError(f"No played tracks found for user {user.id}")

        job = await uow.jobs.create(
            Job(
                user_id=user.id,
                kind=JobKind.TASTE_BUILD,
                input=job_in.model_dump(mode="json"),
            )
        )

    logger.info(
        f"Taste profile build queued: job {job.id}",
        extra={"job_id": str(job.id), "user_id": str(user.id)},
    )
    return job
