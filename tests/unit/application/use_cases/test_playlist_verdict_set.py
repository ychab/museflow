from unittest import mock

import pytest

from museflow.application.use_cases.playlist_verdict_set import set_playlist_verdict
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import PlaylistVerdictNotApplicableError

from tests.unit.factories.entities.playlist import PlaylistFactory
from tests.unit.factories.entities.user import UserFactory


class TestSetPlaylistVerdictUseCase:
    async def test__not_found(self, mock_uow: mock.AsyncMock, mock_playlist_repository: mock.AsyncMock) -> None:
        user = UserFactory.build()
        playlist = PlaylistFactory.build()
        mock_playlist_repository.get.return_value = None

        with pytest.raises(PlaylistNotFoundError):
            await set_playlist_verdict(
                user=user, playlist_id=playlist.id, verdict=Verdict.UP, reason=None, uow=mock_uow
            )

        mock_playlist_repository.upsert_verdict.assert_not_awaited()

    async def test__history(self, mock_uow: mock.AsyncMock, mock_playlist_repository: mock.AsyncMock) -> None:
        user = UserFactory.build()
        playlist = PlaylistFactory.build(type=PlaylistType.HISTORY)
        mock_playlist_repository.get.return_value = playlist

        with pytest.raises(PlaylistVerdictNotApplicableError):
            await set_playlist_verdict(
                user=user, playlist_id=playlist.id, verdict=Verdict.UP, reason=None, uow=mock_uow
            )

        mock_playlist_repository.upsert_verdict.assert_not_awaited()
