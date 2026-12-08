import logging

from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TrackLibraryEmptyError

logger = logging.getLogger(__name__)


async def queue_playlist_history_create(
    user: User,
    job_in: CreateHistoryPlaylistJobInput,
    uow: UnitOfWorkPort,
) -> Job:
    """Records the job that creates a playlist of the history tracks, for a worker to run.

    The checks are not atomic: a provider disconnected or tracks purged right after fail the job instead.

    Raises:
        ProviderAuthTokenNotFoundError: If the user never connected the provider.
        TrackLibraryEmptyError: If the user has no history track to start from.
        JobAlreadyActiveError: If a history playlist is already pending or running for the user.
    """
    async with uow:
        if await uow.auth_tokens.get(user_id=user.id, provider=job_in.provider) is None:
            raise ProviderAuthTokenNotFoundError(f"No {job_in.provider} auth token found.")

        if not await uow.tracks.get_list(user_id=user.id, source=TrackSource.HISTORY, limit=1):
            raise TrackLibraryEmptyError("No history track to build the playlist from")

        job = await uow.jobs.create(
            Job(
                user_id=user.id,
                kind=JobKind.PLAYLIST_HISTORY_CREATE,
                input=job_in.model_dump(mode="json"),
            )
        )

    logger.info(
        f"History playlist queued: job {job.id}",
        extra={"job_id": str(job.id), "user_id": str(user.id)},
    )
    return job
