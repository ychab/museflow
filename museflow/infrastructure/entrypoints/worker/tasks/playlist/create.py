import logging
import uuid
from dataclasses import dataclass
from typing import Self

from celery import Task

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistJobInput
from museflow.application.inputs.explore import CreateExplorationPlaylistJobInput
from museflow.application.inputs.playlist import CreateHistoryPlaylistConfigInput
from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.application.use_cases.playlist_discovery_create import CreateDiscoveryPlaylistUseCase
from museflow.application.use_cases.playlist_exploration_create import CreateExplorationPlaylistUseCase
from museflow.application.use_cases.playlist_get import get_playlist_by_job
from museflow.application.use_cases.playlist_history_create import create_history_playlist
from museflow.application.use_cases.user_get import get_user_by_id
from museflow.domain.entities.job import Job
from museflow.domain.entities.playlist import Playlist
from museflow.domain.enums import JobKind
from museflow.infrastructure.adapters.common.llm.usage import LLMUsageMeter
from museflow.infrastructure.adapters.progress.log import LogProgressAdapter
from museflow.infrastructure.entrypoints.worker.const import JOB_TASK_NAMES
from museflow.infrastructure.entrypoints.worker.dependencies import get_wiring
from museflow.infrastructure.entrypoints.worker.jobs import run_job
from museflow.infrastructure.entrypoints.worker.main import celery_app
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import queue_track_enrichment
from museflow.infrastructure.utils.playlist import build_discovery_playlist_config
from museflow.infrastructure.utils.playlist import build_exploration_playlist_config

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class PlaylistCreateJobResult:
    """What the job keeps of the playlist created: the client reads the playlist itself by its ID."""

    playlist_id: uuid.UUID
    title: str
    tracks_count: int

    @classmethod
    def from_playlist(cls, playlist: Playlist) -> Self:
        return cls(playlist_id=playlist.id, title=playlist.title, tracks_count=len(playlist.tracks))


@celery_app.task(name=JOB_TASK_NAMES[JobKind.PLAYLIST_DISCOVERY_CREATE], bind=True)
def playlist_discovery_create_task(task: Task[[str, str], None], job_id: str, user_id: str) -> None:
    run_job(task, job_id, user_id, playlist_discovery_create_work)


@celery_app.task(name=JOB_TASK_NAMES[JobKind.PLAYLIST_EXPLORATION_CREATE], bind=True)
def playlist_exploration_create_task(task: Task[[str, str], None], job_id: str, user_id: str) -> None:
    run_job(task, job_id, user_id, playlist_exploration_create_work)


@celery_app.task(name=JOB_TASK_NAMES[JobKind.PLAYLIST_HISTORY_CREATE], bind=True)
def playlist_history_create_task(task: Task[[str, str], None], job_id: str, user_id: str) -> None:
    run_job(task, job_id, user_id, playlist_history_create_work)


async def playlist_discovery_create_work(job: Job) -> PlaylistCreateJobResult:
    """Creates the discovery playlist of the job, or returns the one a first try created.

    A run cannot resume halfway, as the advisor answers otherwise each time: a second run starts over, paying the
    advisor again. Accepted risk: a try that dies between the creation on the provider and its save leaves a playlist
    there that the next try cannot know of, and creates another. The provider takes no idempotency key; finding it
    again among the user's playlists costs more than a duplicate the user deletes.
    """
    wiring = get_wiring()
    uow = wiring.build_unit_of_work()
    job_in = CreateDiscoveryPlaylistJobInput.model_validate(job.input)

    user = await get_user_by_id(job.user_id, uow=uow)
    playlist = await get_playlist_by_job(user, job.id, uow=uow)
    if playlist is not None:
        await _queue_enrichment(playlist)
        return PlaylistCreateJobResult.from_playlist(playlist)

    config = build_discovery_playlist_config(
        prompt=job_in.prompt,
        focus=job_in.focus,
        profile_name=job_in.profile_name,
        title=job_in.title,
        playlist_limit=job_in.playlist_limit,
        job_id=job.id,
    )
    meter = LLMUsageMeter()

    try:
        async with (
            wiring.build_provider_library(job_in.provider, user=user, uow=uow) as provider_library,
            wiring.build_advisor(meter=meter) as advisor,
        ):
            use_case = CreateDiscoveryPlaylistUseCase(
                uow=uow,
                provider_library=provider_library,
                cover_cache=wiring.build_album_cover_cache(),
                advisor=advisor,
                progress=LogProgressAdapter(),
            )
            result = await use_case.create_playlist(user=user, config=config)
    finally:
        # For the operator only: the client never sees an amount. A failed try was billed too.
        logger.info(
            f"Job {job.id}: LLM cost ${meter.total_cost:.4f}",
            extra={"job_id": str(job.id), "cost": float(meter.total_cost)},
        )

    await _queue_enrichment(result.playlist)  # type: ignore[arg-type]
    return PlaylistCreateJobResult.from_playlist(result.playlist)  # type: ignore[arg-type]


async def playlist_exploration_create_work(job: Job) -> PlaylistCreateJobResult:
    """Creates the exploration playlist of the job, or returns the one a first try created.

    Started over on a second run, as the discovery is (`playlist_discovery_create_work`), with the same accepted risk.
    """
    wiring = get_wiring()
    uow = wiring.build_unit_of_work()
    job_in = CreateExplorationPlaylistJobInput.model_validate(job.input)

    user = await get_user_by_id(job.user_id, uow=uow)
    playlist = await get_playlist_by_job(user, job.id, uow=uow)
    if playlist is not None:
        await _queue_enrichment(playlist)
        return PlaylistCreateJobResult.from_playlist(playlist)

    config = build_exploration_playlist_config(
        prompt=job_in.prompt,
        title=job_in.title,
        playlist_limit=job_in.playlist_limit,
        job_id=job.id,
    )
    meter = LLMUsageMeter()

    try:
        async with (
            wiring.build_provider_library(job_in.provider, user=user, uow=uow) as provider_library,
            wiring.build_advisor(meter=meter) as advisor,
        ):
            use_case = CreateExplorationPlaylistUseCase(
                uow=uow,
                provider_library=provider_library,
                cover_cache=wiring.build_album_cover_cache(),
                advisor=advisor,
                progress=LogProgressAdapter(),
            )
            result = await use_case.create_playlist(user=user, config=config)
    finally:
        # For the operator only: the client never sees an amount. A failed try was billed too.
        logger.info(
            f"Job {job.id}: LLM cost ${meter.total_cost:.4f}",
            extra={"job_id": str(job.id), "cost": float(meter.total_cost)},
        )

    await _queue_enrichment(result.playlist)  # type: ignore[arg-type]
    return PlaylistCreateJobResult.from_playlist(result.playlist)  # type: ignore[arg-type]


async def playlist_history_create_work(job: Job) -> PlaylistCreateJobResult:
    """Creates the history playlist of the job, or returns the one a first try created.

    Free, it starts over on a second run, with the accepted risk of the discovery (`playlist_discovery_create_work`).
    """
    wiring = get_wiring()
    uow = wiring.build_unit_of_work()
    job_in = CreateHistoryPlaylistJobInput.model_validate(job.input)

    user = await get_user_by_id(job.user_id, uow=uow)
    playlist = await get_playlist_by_job(user, job.id, uow=uow)
    if playlist is not None:
        return PlaylistCreateJobResult.from_playlist(playlist)

    config = CreateHistoryPlaylistConfigInput(
        **job_in.model_dump(exclude={"provider"}),
        job_id=job.id,
    )

    async with wiring.build_provider_library(job_in.provider, user=user, uow=uow) as provider_library:
        result = await create_history_playlist(user=user, config=config, uow=uow, provider_library=provider_library)

    return PlaylistCreateJobResult.from_playlist(result.playlist)  # type: ignore[arg-type]


async def _queue_enrichment(playlist: Playlist) -> None:
    """Queued on a resumed job too, whose first try may have died between the playlist's save and this."""
    await queue_track_enrichment(user_id=playlist.user_id, playlist_id=playlist.id)
