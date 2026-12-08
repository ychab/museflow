from typing import Annotated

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
from museflow.application.use_cases.track_delete import DeleteTracksUseCase
from museflow.application.use_cases.track_enrich_queue import queue_track_enrichment
from museflow.application.use_cases.track_history_import_queue import queue_history_import
from museflow.application.use_cases.track_search import search_tracks
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import SourceFilter
from museflow.domain.mappers.track import to_track_source
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_DEFAULT
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_MAX
from museflow.infrastructure.entrypoints.api.dependencies import ArchiveReaderDep
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import DefaultLLMBudgetsDep
from museflow.infrastructure.entrypoints.api.dependencies import FileStorageDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.dependencies import WiringDep
from museflow.infrastructure.entrypoints.api.errors import LLM_BUDGET_EXCEEDED_RESPONSE
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_cursor
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_track_page_key
from museflow.infrastructure.entrypoints.api.v1.schemas.common import CursorPageResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponseAdapter
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackBatchDeleteRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackBatchDeleteResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackResponse
from museflow.infrastructure.entrypoints.api.v1.utils import set_job_retry_after

router = APIRouter()


@router.get(
    "",
    name="track_search",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or its cursor is not one this API gave",
        },
    },
)
async def find_tracks(
    *,
    provider: Annotated[MusicProvider, Query(description="The tracks linked to this provider")],
    artist: Annotated[
        str | None,
        Query(min_length=1, max_length=255, description="The tracks whose primary artist contains it, ignoring case"),
    ] = None,
    name: Annotated[
        str | None,
        Query(min_length=1, max_length=255, description="The tracks whose name contains it, ignoring case"),
    ] = None,
    source: Annotated[SourceFilter, Query(description="The tracks of this source")] = SourceFilter.ALL,
    # Bounds the decoding: a key holds a name of up to `TRACK_NAME_MAX_LENGTH` characters, 4 bytes each at most, then
    # base64 adds a third
    cursor: Annotated[
        str | None,
        Query(max_length=4_096, description="The `next_cursor` of the previous page; none for the first one"),
    ] = None,
    limit: Annotated[
        int, Query(ge=1, le=PAGE_LIMIT_MAX, description="How many tracks the page holds")
    ] = PAGE_LIMIT_DEFAULT,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> CursorPageResponse[TrackResponse]:
    """The user's tracks matching the filters, sorted by name, one page at a time: to find the ones to delete.

    Keep the filters from one page to the next: the cursor only says where the previous page ended. A track added or
    deleted meanwhile shifts no page.
    """
    # Accepted risk: no rate limit. A search reads all of the user's tracks, a few thousand rows (a `%…%` pattern uses
    # no index): a user flooding it loads the shared database. A per-user limit, as on the login, would close it.
    try:
        after = to_track_page_key(cursor) if cursor is not None else None
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The cursor is invalid: start again from the first page",
        ) from e

    page = await search_tracks(
        user_id=current_user.id,
        provider=provider,
        artist=artist,
        name=name,
        source=to_track_source(source),
        after=after,
        limit=limit,
        uow=uow,
    )

    return CursorPageResponse[TrackResponse](
        items=[TrackResponse.model_validate(track) for track in page.items],
        next_cursor=to_cursor(page.next_key) if page.next_key is not None else None,
    )


# A POST, not a DELETE with a body, which HTTP gives no meaning to and some proxies drop; nor the IDs in the query,
# where a few hundred of them outgrow the URL length servers accept (8 KB for nginx)
@router.post("/batch-delete", name="track_batch_delete")
async def batch_delete_tracks(
    *,
    tracks_in: TrackBatchDeleteRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> TrackBatchDeleteResponse:
    """Deletes the tracks picked from the search: unlinks the provider from them, then deletes those left with no
    provider.
    """
    use_case = DeleteTracksUseCase(user_id=current_user.id, provider=tracks_in.provider, uow=uow)
    deleted_count = await use_case.delete(track_ids=tracks_in.track_ids)

    return TrackBatchDeleteResponse(deleted_count=deleted_count)


@router.post(
    "/streaming-history",
    name="track_streaming_history_import",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {"model": ProblemDetails, "description": "A history import is already running"},
        status.HTTP_413_CONTENT_TOO_LARGE: {"model": ProblemDetails, "description": "The archive is too large"},
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {"model": ProblemDetails, "description": "Not a zip archive"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or the archive holds no streaming history file",
        },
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
    wiring: WiringDep,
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
        streaming_history=wiring.build_streaming_history(provider),
    )

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    set_job_retry_after(response, job)
    return JobResponseAdapter.validate_python(job, from_attributes=True)


@router.post(
    "/enrichment",
    name="track_enrich",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": "An enrichment is already running, or no track lacks the fields",
        },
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
    set_job_retry_after(response, job)
    return JobResponseAdapter.validate_python(job, from_attributes=True)
