import uuid
from unittest import mock

import pytest

from museflow.application.use_cases.playback_control import ControlPlaybackUseCase
from museflow.domain.entities.track import Track
from museflow.domain.exceptions import TrackNotFoundError
from museflow.domain.exceptions import TrackNotLinkedError

from tests.unit.factories.entities.track import UserTrackFactory


class TestControlPlaybackUseCase:
    @pytest.fixture
    def use_case(self, mock_uow: mock.AsyncMock, mock_provider_library: mock.AsyncMock) -> ControlPlaybackUseCase:
        return ControlPlaybackUseCase(user_id=uuid.uuid4(), uow=mock_uow, provider_library=mock_provider_library)

    async def test__play__track_not_found(
        self,
        use_case: ControlPlaybackUseCase,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
    ) -> None:
        mock_track_repository.search.return_value = []

        with pytest.raises(TrackNotFoundError):
            await use_case.play(uuid.uuid4())

        mock_provider_library.play_track.assert_not_awaited()

    async def test__play__track_not_linked(
        self,
        use_case: ControlPlaybackUseCase,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
    ) -> None:
        track = mock.Mock(spec=Track)
        track.get_provider_id.return_value = None
        user_track = UserTrackFactory.build(track=track)
        mock_track_repository.search.return_value = [user_track]

        with pytest.raises(TrackNotLinkedError):
            await use_case.play(user_track.id)

        mock_provider_library.play_track.assert_not_awaited()
