from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import File
from fastapi import Query
from fastapi import Request
from fastapi import Response
from fastapi import status

from pydantic import StringConstraints

from museflow.application.inputs.history import ImportStreamingHistoryConfigInput
from museflow.application.inputs.track import TrackNameFilter
from museflow.application.use_cases.track_album_cover_list import get_album_covers
from museflow.application.use_cases.track_delete import DeleteTracksUseCase
from museflow.application.use_cases.track_history_import_queue import queue_history_import
from museflow.application.use_cases.track_search import search_tracks
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import SourceFilter
from museflow.domain.mappers.track import to_track_source
from museflow.infrastructure.entrypoints.api.const import JOB_QUEUED_RESPONSE
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_DEFAULT
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_MAX
from museflow.infrastructure.entrypoints.api.const import PROVIDER_TRACK_ID_MAX_LENGTH
from museflow.infrastructure.entrypoints.api.const import TRACK_COVERS_MAX
from museflow.infrastructure.entrypoints.api.dependencies import AlbumCoverCacheDep
from museflow.infrastructure.entrypoints.api.dependencies import ArchiveReaderDep
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import FileStorageDep
from museflow.infrastructure.entrypoints.api.dependencies import ProviderCatalogDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.dependencies import WiringDep
from museflow.infrastructure.entrypoints.api.dependencies import get_current_user
from museflow.infrastructure.entrypoints.api.exceptions import TrackCursorInvalidError
from museflow.infrastructure.entrypoints.api.routing import TokenFirstRoute
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_album_cover_response
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_cursor
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_track_page_key
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_track_response
from museflow.infrastructure.entrypoints.api.v1.schemas.common import CursorPageResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import TrackHistoryImportJobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackBatchDeleteRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackBatchDeleteResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackCoversResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackHistoryImportRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackResponse
from museflow.infrastructure.entrypoints.api.v1.utils import set_job_retry_after

# Letters and digits only: a comma or a space would slip other IDs into the provider's request
type ProviderTrackId = Annotated[
    str, StringConstraints(min_length=1, max_length=PROVIDER_TRACK_ID_MAX_LENGTH, pattern=r"^[0-9A-Za-z]+$")
]

# Every route here needs a login, and one takes an upload
router = APIRouter(route_class=TokenFirstRoute)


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
        TrackNameFilter | None,
        Query(description="The tracks whose primary artist contains it, ignoring case"),
    ] = None,
    name: Annotated[
        TrackNameFilter | None,
        Query(description="The tracks whose name contains it, ignoring case"),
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
        raise TrackCursorInvalidError() from e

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
        items=[to_track_response(user_track) for user_track in page.items],
        next_cursor=to_cursor(page.next_key) if page.next_key is not None else None,
    )


# The user is not read: the login only keeps the route from serving anyone the provider's catalogue
@router.get("/covers", name="track_cover_list", dependencies=[Depends(get_current_user)])
async def list_track_covers(
    *,
    provider: Annotated[MusicProvider, Query(description="The provider of the IDs")],
    ids: Annotated[
        list[ProviderTrackId],
        Query(min_length=1, max_length=TRACK_COVERS_MAX, description="The tracks' IDs at the provider"),
    ],
    cache: AlbumCoverCacheDep,
    catalog: ProviderCatalogDep,
) -> TrackCoversResponse:
    """The album covers of tracks, as URLs on the provider's servers, which the client loads the images from.

    A route of its own, so that a page of tracks never waits for the provider: show a placeholder meanwhile. The
    covers of tracks seen recently answer at once, the others take the time of a call to the provider. A playlist
    shows the cover of its first track.
    """
    covers = await get_album_covers(provider=provider, provider_ids=ids, cache=cache, catalog=catalog)

    return TrackCoversResponse(
        provider=provider,
        covers={provider_id: to_album_cover_response(cover) for provider_id, cover in covers.items()},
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
    """Deletes the tracks picked from the search, with their plays and ratings."""
    use_case = DeleteTracksUseCase(user_id=current_user.id, provider=tracks_in.provider, uow=uow)
    deleted_count = await use_case.delete(user_track_ids=tracks_in.track_ids)

    return TrackBatchDeleteResponse(deleted_count=deleted_count)


@router.post(
    "/streaming-history",
    name="track_streaming_history_import",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_202_ACCEPTED: JOB_QUEUED_RESPONSE,
        status.HTTP_409_CONFLICT: {"model": ProblemDetails, "description": "A history import is already running"},
        status.HTTP_413_CONTENT_TOO_LARGE: {"model": ProblemDetails, "description": "The archive is too large"},
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {"model": ProblemDetails, "description": "Not a zip archive"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or the archive holds no streaming history file",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ProblemDetails,
            "description": "The archive could not be stored: no import is queued",
        },
    },
)
async def import_streaming_history(
    *,
    history_in: Annotated[TrackHistoryImportRequest, File()],
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    file_storage: FileStorageDep,
    archive_reader: ArchiveReaderDep,
    wiring: WiringDep,
) -> TrackHistoryImportJobResponse:
    """Queues the import of a streaming history export: poll the job it answers until it is done or failed.

    The archive is stored as is; a worker extracts and imports it.
    """
    content = await history_in.archive.read()

    job = await queue_history_import(
        user=current_user,
        archive=content,
        provider=history_in.provider,
        # The server decides what a play is, not the API client: every user's data reads alike
        min_ms_played=ImportStreamingHistoryConfigInput.min_ms_played,
        purge=history_in.purge,
        uow=uow,
        file_storage=file_storage,
        archive_reader=archive_reader,
        streaming_history=wiring.build_streaming_history(history_in.provider),
    )

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    set_job_retry_after(response, job)
    return TrackHistoryImportJobResponse.model_validate(job)
