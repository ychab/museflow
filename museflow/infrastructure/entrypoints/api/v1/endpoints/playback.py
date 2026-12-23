from typing import Any
from typing import Final

from fastapi import APIRouter
from fastapi import status

from museflow.application.use_cases.playback_control import ControlPlaybackUseCase
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.dependencies import WiringDep
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.schemas.playback import PlaybackPauseRequest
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
    wiring: WiringDep,
) -> None:
    """Starts a track on the user's active device, in place of what plays.

    With no active device, the user starts a track in the provider's app, then the request is sent again: opening the
    app is not enough.
    """
    async with wiring.build_provider_library(
        play_in.provider, user=current_user, uow=uow, interactive=True
    ) as provider_library:
        use_case = ControlPlaybackUseCase(user_id=current_user.id, uow=uow, provider_library=provider_library)
        await use_case.play(user_track_id=play_in.track_id)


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
    pause_in: PlaybackPauseRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    wiring: WiringDep,
) -> None:
    """Pauses the user's active device, whatever it plays; already paused, it stays so."""
    async with wiring.build_provider_library(
        pause_in.provider, user=current_user, uow=uow, interactive=True
    ) as provider_library:
        use_case = ControlPlaybackUseCase(user_id=current_user.id, uow=uow, provider_library=provider_library)
        await use_case.pause()
