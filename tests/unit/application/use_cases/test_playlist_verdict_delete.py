from unittest import mock

import pytest

from museflow.application.use_cases.playlist_verdict_delete import delete_playlist_verdict
from museflow.domain.exceptions import PlaylistNotFoundError

from tests.unit.factories.entities.playlist import PlaylistFactory
from tests.unit.factories.entities.user import UserFactory


class TestDeletePlaylistVerdictUseCase:
    async def test__not_found(self, mock_uow: mock.AsyncMock, mock_playlist_repository: mock.AsyncMock) -> None:
        user = UserFactory.build()
        playlist = PlaylistFactory.build()
        mock_playlist_repository.get.return_value = None

        with pytest.raises(PlaylistNotFoundError):
            await delete_playlist_verdict(user=user, playlist_id=playlist.id, uow=mock_uow)

        mock_playlist_repository.delete_verdict.assert_not_awaited()
