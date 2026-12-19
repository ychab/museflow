import uuid
from typing import Annotated

from fastapi import APIRouter
from fastapi import Query
from fastapi import Request
from fastapi import Response
from fastapi import status

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistJobInput
from museflow.application.inputs.explore import CreateExplorationPlaylistJobInput
from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.application.use_cases.playlist_delete import DeletePlaylistUseCase
from museflow.application.use_cases.playlist_discovery_create_queue import queue_playlist_discovery_create
from museflow.application.use_cases.playlist_exploration_create_queue import queue_playlist_exploration_create
from museflow.application.use_cases.playlist_get import get_playlist
from museflow.application.use_cases.playlist_history_create_queue import queue_playlist_history_create
from museflow.application.use_cases.playlist_list import get_playlists
from museflow.application.use_cases.playlist_verdict_delete import delete_playlist_verdict
from museflow.application.use_cases.playlist_verdict_set import set_playlist_verdict
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.entrypoints.api.const import JOB_QUEUED_RESPONSE
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import DefaultLLMBudgetsDep
from museflow.infrastructure.entrypoints.api.dependencies import PageParamsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.dependencies import WiringDep
from museflow.infrastructure.entrypoints.api.errors import LLM_BUDGET_EXCEEDED_RESPONSE
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.mappers.playlists import to_playlist_response
from museflow.infrastructure.entrypoints.api.v1.mappers.playlists import to_playlist_summary_response
from museflow.infrastructure.entrypoints.api.v1.schemas.common import PageResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import PlaylistDiscoveryCreateJobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import PlaylistExplorationCreateJobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import PlaylistHistoryCreateJobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistSummaryResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.playlists import PlaylistVerdictRequest
from museflow.infrastructure.entrypoints.api.v1.utils import set_job_retry_after

router = APIRouter()


@router.get("", name="playlist_list")
async def list_playlists(
    *,
    type: Annotated[PlaylistType | None, Query(description="Only the playlists of this type")] = None,
    provider: Annotated[MusicProvider | None, Query(description="Only the playlists of this provider")] = None,
    page_params: PageParamsDep,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PageResponse[PlaylistSummaryResponse]:
    """The user's playlists, the newest first, without their tracks."""
    page = await get_playlists(
        user=current_user,
        uow=uow,
        type=type,
        provider=provider,
        limit=page_params.limit,
        offset=page_params.offset,
    )
    return PageResponse[PlaylistSummaryResponse](
        items=[to_playlist_summary_response(playlist) for playlist in page.items],
        total=page.total,
        limit=page_params.limit,
        offset=page.offset,
    )


@router.post(
    "/discovery",
    name="playlist_discovery_create",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_202_ACCEPTED: JOB_QUEUED_RESPONSE,
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "No taste profile has this name"},
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": "The provider is not connected, the profile is still building, or a discovery is running",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: LLM_BUDGET_EXCEEDED_RESPONSE,
    },
)
async def create_discovery_playlist(
    *,
    job_in: CreateDiscoveryPlaylistJobInput,
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    default_budgets: DefaultLLMBudgetsDep,
    uow: UnitOfWorkDep,
) -> PlaylistDiscoveryCreateJobResponse:
    """Queues a playlist of tracks the user does not know, suggested by an LLM from their taste profile: poll the job
    it answers until it is done or failed, then read the playlist by its ID.

    A job that failed saved no playlist: send the request again.
    """
    job = await queue_playlist_discovery_create(
        user=current_user, job_in=job_in, default_budgets=default_budgets, uow=uow
    )

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    set_job_retry_after(response, job)
    return PlaylistDiscoveryCreateJobResponse.model_validate(job)


@router.post(
    "/exploration",
    name="playlist_exploration_create",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_202_ACCEPTED: JOB_QUEUED_RESPONSE,
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": "The provider is not connected, the user has no track, or an exploration is running",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: LLM_BUDGET_EXCEEDED_RESPONSE,
    },
)
async def create_exploration_playlist(
    *,
    job_in: CreateExplorationPlaylistJobInput,
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    default_budgets: DefaultLLMBudgetsDep,
    uow: UnitOfWorkDep,
) -> PlaylistExplorationCreateJobResponse:
    """Queues a playlist of the tracks the user does not know from their favourite artists, picked by an LLM: poll the
    job it answers, at the pace of its `Retry-After`, until it is done or failed, then read the playlist by its ID.

    A job that failed saved no playlist: send the request again.
    """
    job = await queue_playlist_exploration_create(
        user=current_user, job_in=job_in, default_budgets=default_budgets, uow=uow
    )

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    set_job_retry_after(response, job)
    return PlaylistExplorationCreateJobResponse.model_validate(job)


@router.post(
    "/history",
    name="playlist_history_create",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_202_ACCEPTED: JOB_QUEUED_RESPONSE,
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": "The provider is not connected, the user has no history track, or a history playlist is being created",
        },
    },
)
async def create_history_playlist(
    *,
    job_in: CreateHistoryPlaylistJobInput,
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PlaylistHistoryCreateJobResponse:
    """Queues a playlist of the user's history tracks, filtered and ordered, with no LLM: poll the job it answers until
    it is done or failed, then read the playlist by its ID.

    A job that failed saved no playlist: send the request again.
    """
    job = await queue_playlist_history_create(user=current_user, job_in=job_in, uow=uow)

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    set_job_retry_after(response, job)
    return PlaylistHistoryCreateJobResponse.model_validate(job)


@router.get(
    "/{playlist_id}",
    name="playlist_get",
    responses={status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such playlist"}},
)
async def view_playlist(
    playlist_id: uuid.UUID,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PlaylistResponse:
    """A playlist with its tracks, in its order."""
    playlist = await get_playlist(user=current_user, playlist_id=playlist_id, uow=uow)
    return to_playlist_response(playlist)


@router.delete(
    "/{playlist_id}",
    name="playlist_delete",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such playlist"},
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": "Unless `include_remote` is false: the provider is not connected",
        },
        status.HTTP_502_BAD_GATEWAY: {
            "model": ProblemDetails,
            "description": "Unless `include_remote` is false: the provider failed, the playlist is kept",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ProblemDetails,
            "description": "Unless `include_remote` is false: the provider is rate limiting, the playlist is kept",
        },
    },
)
async def remove_playlist(
    *,
    playlist_id: uuid.UUID,
    include_remote: Annotated[
        bool,
        Query(description="Remove it from the provider's library too; false keeps it there, as when disconnected"),
    ] = True,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    wiring: WiringDep,
) -> None:
    """Deletes a playlist, from the provider's library too unless told otherwise: sent again after an error, it
    finishes the deletion.
    """
    use_case = DeletePlaylistUseCase(user_id=current_user.id, uow=uow)

    if not include_remote:
        await use_case.delete(playlist_id=playlist_id)
        return

    playlist = await use_case.find(playlist_id=playlist_id)

    # Accepted risk: a request dying once the provider removed it, before it is deleted here, keeps it here. The client
    # got an error and sends the request again: the provider ignores a playlist it no longer has.
    async with wiring.build_provider_library(playlist.provider, user=current_user, uow=uow) as provider_library:
        await use_case.delete_remote(playlist=playlist, provider_libraries={playlist.provider: provider_library})


@router.put(
    "/{playlist_id}/verdict",
    name="playlist_verdict_set",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such playlist"},
        status.HTTP_409_CONFLICT: {"model": ProblemDetails, "description": "It is a history playlist"},
    },
)
async def judge_playlist(
    playlist_id: uuid.UUID,
    verdict_in: PlaylistVerdictRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Says whether a discovery or an exploration playlist is any good, as a whole: the latest verdict wins, its reason
    included.

    The verdict is kept once the playlist is deleted, without its title, its prompt nor its tracks.
    """
    await set_playlist_verdict(
        user=current_user,
        playlist_id=playlist_id,
        verdict=verdict_in.verdict,
        reason=verdict_in.reason,
        uow=uow,
    )


@router.delete(
    "/{playlist_id}/verdict",
    name="playlist_verdict_delete",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such playlist"}},
)
async def remove_playlist_verdict(
    playlist_id: uuid.UUID,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Takes the verdict on a playlist back, if there is one."""
    await delete_playlist_verdict(user=current_user, playlist_id=playlist_id, uow=uow)
