import uuid
from typing import Annotated
from typing import Literal

from fastapi import APIRouter
from fastapi import File
from fastapi import Form
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from fastapi import Response
from fastapi import UploadFile
from fastapi import status

from museflow.application.inputs.enrich import EnrichTracksJobInput
from museflow.application.inputs.history import ImportStreamingHistoryConfigInput
from museflow.application.use_cases.track_enrich_queue import queue_track_enrichment
from museflow.application.use_cases.track_history_import_queue import queue_history_import
from museflow.application.use_cases.track_rate import RateTrackUseCase
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import SourceFilter
from museflow.domain.enums import TrackSource
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_DEFAULT
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_MAX
from museflow.infrastructure.entrypoints.api.dependencies import ArchiveReaderDep
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import DefaultLLMBudgetsDep
from museflow.infrastructure.entrypoints.api.dependencies import FileStorageDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.errors import LLM_BUDGET_EXCEEDED_RESPONSE
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponseAdapter
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackRatingRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackRatingsResetResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackResponse

router = APIRouter()


@router.post(
    "/streaming-history",
    name="track_streaming_history_import",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {"model": ProblemDetails, "description": "A history import is already running"},
        status.HTTP_413_CONTENT_TOO_LARGE: {"model": ProblemDetails, "description": "The archive is too large"},
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {"model": ProblemDetails, "description": "Not a zip archive"},
    },
)
async def import_streaming_history(
    *,
    archive: Annotated[
        UploadFile, File(description="The zip archive of the extended streaming history, as Spotify delivers it")
    ],
    provider: Annotated[
        MusicProvider, Form(description="The music provider the export comes from")
    ] = MusicProvider.SPOTIFY,
    min_duration_played: Annotated[
        int, Form(ge=0, le=86_400, description="The least a play lasted to be kept, in seconds")
    ] = ImportStreamingHistoryConfigInput.min_ms_played // 1_000,
    purge: Annotated[bool, Form(description="Purges the existing tracks before the import")] = False,
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    file_storage: FileStorageDep,
    archive_reader: ArchiveReaderDep,
) -> JobResponse:
    """Queues the import of a streaming history export: poll the job it answers until it is done or failed.

    The archive is stored as is; a worker extracts and imports it. Its size is capped by the reverse proxy in front.
    """
    content = await archive.read()

    job = await queue_history_import(
        user=current_user,
        archive=content,
        provider=provider,
        min_ms_played=min_duration_played * 1_000,
        purge=purge,
        uow=uow,
        file_storage=file_storage,
        archive_reader=archive_reader,
    )

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    return JobResponseAdapter.validate_python(job, from_attributes=True)


@router.post(
    "/enrichment",
    name="track_enrich",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {"model": ProblemDetails, "description": "An enrichment is already running"},
        status.HTTP_429_TOO_MANY_REQUESTS: LLM_BUDGET_EXCEEDED_RESPONSE,
    },
)
async def enrich_tracks(
    *,
    job_in: EnrichTracksJobInput,
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    default_budgets: DefaultLLMBudgetsDep,
    uow: UnitOfWorkDep,
) -> JobResponse:
    """Queues the enrichment of the tracks missing a field (genres, moods, sung languages) by an LLM: poll the job it
    answers until it is done or failed.

    A job that failed midway left the tracks it enriched saved: queue another one, which enriches the rest.

    With `reset`, every track loses the fields asked for when the job is queued, and is enriched again: until the job
    is done, those tracks have no tags (a taste profile built meanwhile sees them empty), and the old tags are lost.
    Queue it with budget ahead: a job stopped by the LLM quota leaves the rest empty until the next period.
    """
    job = await queue_track_enrichment(user=current_user, job_in=job_in, default_budgets=default_budgets, uow=uow)

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    return JobResponseAdapter.validate_python(job, from_attributes=True)


@router.get(
    "/rating-queue",
    name="track_rating_queue",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or filters the discovery queue by artist",
        },
    },
)
async def list_rating_queue(
    *,
    source: Annotated[
        Literal[SourceFilter.HISTORY, SourceFilter.DISCOVERY],
        Query(description="The tracks to rate: from the imported history, or suggested by a discovery playlist"),
    ],
    artist: Annotated[
        str | None, Query(min_length=1, description="History only: the tracks of this primary artist")
    ] = None,
    limit: Annotated[
        int, Query(ge=1, le=PAGE_LIMIT_MAX, description="How many tracks to answer")
    ] = PAGE_LIMIT_DEFAULT,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> list[TrackResponse]:
    """The next tracks to rate, none of them rated yet: the history ones the most played first, without those skipped
    for good; the discovery ones the newest first.

    Rate or skip them, then ask again: a rated track leaves the queue, so there is no offset to page with. A playlist's
    tracks, with their ratings, come with the playlist.
    """
    # Not silently ignored: a client filtering by artist would take the whole queue for that artist's
    if source == SourceFilter.DISCOVERY and artist is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The artist filter applies to the history queue only",
        )

    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    if source == SourceFilter.HISTORY:
        tracks = await use_case.find_history(limit=limit, artist=artist)
    else:
        tracks = await use_case.find_discovery(limit=limit)

    return [TrackResponse.model_validate(track) for track in tracks]


@router.delete("/ratings", name="track_ratings_reset")
async def reset_ratings(
    *,
    source: Annotated[
        Literal[SourceFilter.HISTORY, SourceFilter.DISCOVERY],
        Query(description="The tracks whose ratings are cleared, so that they are rated again"),
    ],
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> TrackRatingsResetResponse:
    """Clears the ratings of every track of a source: they come back to the rating queue. The tracks skipped for good
    stay skipped.
    """
    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    reset_count = await use_case.reset_scores(source=TrackSource[source.name])
    return TrackRatingsResetResponse(reset_count=reset_count)


@router.put(
    "/{track_id}/rating",
    name="track_rate",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such track"}},
)
async def rate_track(
    track_id: uuid.UUID,
    rating_in: TrackRatingRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Rates a track, or rates it again: the latest score wins."""
    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    await use_case.rate(track_id=track_id, score=rating_in.score)


@router.put(
    "/{track_id}/skip",
    name="track_skip",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such track"}},
)
async def skip_track(
    track_id: uuid.UUID,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Skips a track for good: it never comes back to the history rating queue."""
    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    await use_case.skip(track_id=track_id)
