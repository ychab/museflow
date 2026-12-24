from typing import Annotated
from typing import Any
from typing import Final

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Query
from fastapi import status

from museflow.application.use_cases.playback_control import ControlPlaybackUseCase
from museflow.application.use_cases.playback_duration_get import get_playback_duration
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import InteractiveProviderLibraryDep
from museflow.infrastructure.entrypoints.api.dependencies import ProviderCatalogDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.dependencies import get_current_user
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.schemas.common import ProviderTrackId
from museflow.infrastructure.entrypoints.api.v1.schemas.playback import PlaybackDurationResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.playback import PlaybackPlayRequest

PROVIDER_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_502_BAD_GATEWAY: {"model": ProblemDetails, "description": "The provider failed"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ProblemDetails,
        "description": "The provider is rate limiting: answered at once rather than after a long wait",
    },
}

# No sound goes through the API: it sends the command to the provider, which plays on the user's device
router = APIRouter(responses=PROVIDER_RESPONSES)


@router.post(
    "/play",
    name="playback_play",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such track"},
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": (
                "Nothing was started: the provider is not connected, has no active device, needs a Premium account or "
                "refuses the command, or the track is not linked to it"
            ),
        },
    },
)
async def play_track(
    play_in: PlaybackPlayRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    provider_library: InteractiveProviderLibraryDep,
) -> None:
    """Starts a track on the user's active device, at `position_ms`, in place of what plays.

    To resume after a pause or to move in the track, send it again with the position.

    With no active device, the user starts a track in the provider's app, then the request is sent again: opening the
    app is not enough.
    """
    use_case = ControlPlaybackUseCase(user_id=current_user.id, uow=uow, provider_library=provider_library)
    await use_case.play(user_track_id=play_in.track_id, position_ms=play_in.position_ms)


@router.post(
    "/pause",
    name="playback_pause",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": (
                "The provider is not connected, has no active device, needs a Premium account or refuses the command"
            ),
        },
    },
)
async def pause_playback(
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    provider_library: InteractiveProviderLibraryDep,
) -> None:
    """Pauses the user's active device, whatever it plays; already paused, it stays so."""
    use_case = ControlPlaybackUseCase(user_id=current_user.id, uow=uow, provider_library=provider_library)
    await use_case.pause()


# Accepted risk: no cache nor per-user limit. Each call takes a slot of the provider's rate limit, shared by every user
# and the jobs: a user flooding it slows them down. A per-user limit, as on the login, would close it.
# The user is not read: the login only keeps the route from serving anyone the provider's catalogue
@router.get("/duration", name="playback_duration_get", dependencies=[Depends(get_current_user)])
async def read_playback_duration(
    provider_id: Annotated[ProviderTrackId, Query(alias="id", description="The track's ID at the provider")],
    catalog: ProviderCatalogDep,
) -> PlaybackDurationResponse:
    """How long a track lasts, as read from the provider: ask for it when the track starts, to draw its progress bar.

    A failure is no reason to stop the sound: only leave the bar out.
    """
    return PlaybackDurationResponse(duration_ms=await get_playback_duration(provider_id=provider_id, catalog=catalog))
