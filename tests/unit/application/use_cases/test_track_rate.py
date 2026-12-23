import uuid
from unittest import mock

import pytest

from museflow.application.use_cases.track_rate import RateTrackUseCase
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import RateScoreInvalidError


class TestRateTrackUseCase:
    @pytest.fixture
    def user_id(self) -> uuid.UUID:
        return uuid.uuid4()

    @pytest.fixture
    def use_case(self, user_id: uuid.UUID, mock_uow: mock.AsyncMock) -> RateTrackUseCase:
        return RateTrackUseCase(user_id=user_id, uow=mock_uow)

    async def test__find_playlist__not_found(
        self,
        use_case: RateTrackUseCase,
        mock_playlist_repository: mock.AsyncMock,
    ) -> None:
        mock_playlist_repository.get.return_value = None

        with pytest.raises(PlaylistNotFoundError):
            await use_case.find_playlist_tracks(playlist_id=uuid.uuid4())

    @pytest.mark.parametrize("score", [-1, 11])
    async def test__rate__score_out_of_range(
        self,
        use_case: RateTrackUseCase,
        mock_track_repository: mock.AsyncMock,
        score: int,
    ) -> None:
        with pytest.raises(RateScoreInvalidError):
            await use_case.rate(user_track_id=uuid.uuid4(), score=score)

        mock_track_repository.rate.assert_not_awaited()
