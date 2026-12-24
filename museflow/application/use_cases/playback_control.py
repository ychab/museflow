import uuid

from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.exceptions import TrackNotFoundError
from museflow.domain.exceptions import TrackNotLinkedError


class ControlPlaybackUseCase:
    """Plays the user's tracks on their active device at the provider, whatever they listen for."""

    def __init__(self, user_id: uuid.UUID, uow: UnitOfWorkPort, provider_library: ProviderLibraryPort) -> None:
        self._user_id = user_id
        self._uow = uow
        self._provider_library = provider_library

    async def play(self, user_track_id: uuid.UUID, position_ms: int = 0) -> None:
        """Starts the track in place of what plays.

        Raises:
            TrackNotFoundError: If the user has no such track.
            TrackNotLinkedError: If the provider has no known version of the track.
            ProviderNoActiveDeviceError: If no device is currently active.
            ProviderPremiumRequiredError: If the user's account doesn't support playback control.
            ProviderPlaybackRefusedError: If the provider refuses the command for another reason.
        """
        async with self._uow as uow:
            user_tracks = await uow.tracks.search(user_id=self._user_id, user_track_id=user_track_id)

        if not user_tracks:
            raise TrackNotFoundError()

        track_provider_id = user_tracks[0].track.get_provider_id(self._provider_library.provider)
        if track_provider_id is None:
            raise TrackNotLinkedError()

        await self._provider_library.play_track(track_provider_id, position_ms=position_ms)

    async def pause(self) -> None:
        """Pauses what plays, whoever started it; already paused, it stays so.

        Raises:
            ProviderNoActiveDeviceError: If no device is currently active.
            ProviderPremiumRequiredError: If the user's account doesn't support playback control.
            ProviderPlaybackRefusedError: If the provider refuses the command for another reason.
        """
        await self._provider_library.pause_playback()
