import uuid
from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.domain.entities.user import User
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist.view import playlist_view_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.playlist import PlaylistFactory
from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.entities.track import UserTrackFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.view"


class TestPlaylistViewParserCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_view_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_view_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = PlaylistFactory.build(tracks=[])
            yield patched

    def test__nominal(self, runner: CliRunner) -> None:
        playlist_id = uuid.uuid4()
        result = runner.invoke(app, ["playlist", "view", str(playlist_id), "--email", "test@example.com"])
        assert result.exit_code == 0

    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        playlist_id = uuid.uuid4()
        result = runner.invoke(app, ["playlist", "view", str(playlist_id), "--email", "notanemail"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "Invalid value for '--email'" in output

    def test__playlist_id__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "view", "not-a-uuid", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "Invalid value for 'playlist_id'" in output


class TestPlaylistViewCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_view_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_view_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(self, mock_playlist_view_logic: mock.AsyncMock, runner: CliRunner) -> None:
        track_with_score = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist A"]), score=8)
        track_without_score = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist B"]), score=None)
        mock_playlist_view_logic.return_value = PlaylistFactory.build(tracks=[track_with_score, track_without_score])
        playlist_id = uuid.uuid4()

        result = runner.invoke(app, ["playlist", "view", str(playlist_id), "--email", "test@example.com"])
        assert result.exit_code == 0

    def test__without_tracks(self, mock_playlist_view_logic: mock.AsyncMock, runner: CliRunner) -> None:
        mock_playlist_view_logic.return_value = PlaylistFactory.build(tracks=[])

        result = runner.invoke(app, ["playlist", "view", str(uuid.uuid4()), "--email", "test@example.com"])
        assert result.exit_code == 0

    def test__narrow_terminal__ids_kept_whole(
        self,
        mock_playlist_view_logic: mock.AsyncMock,
        runner: CliRunner,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("COLUMNS", "80")
        user_track = UserTrackFactory.build()
        mock_playlist_view_logic.return_value = PlaylistFactory.build(title="[/b]", tracks=[user_track])

        result = runner.invoke(app, ["playlist", "view", str(uuid.uuid4()), "--email", "test@example.com"])
        assert result.exit_code == 0
        assert str(user_track.id) in result.output
        # Brackets in a title are text, not a style tag
        assert "[/b]" in result.output

    def test__user_not_found(
        self,
        mock_playlist_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_view_logic.side_effect = UserNotFoundError()
        playlist_id = uuid.uuid4()

        result = runner.invoke(app, ["playlist", "view", str(playlist_id), "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "User not found with email: test@example.com" in output

    def test__playlist_not_found(
        self,
        mock_playlist_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_view_logic.side_effect = PlaylistNotFoundError()
        playlist_id = uuid.uuid4()

        result = runner.invoke(app, ["playlist", "view", str(playlist_id), "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert f"Playlist {playlist_id} not found." in output

    def test__generic_exception(
        self,
        mock_playlist_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_view_logic.side_effect = Exception("Boom")
        playlist_id = uuid.uuid4()

        result = runner.invoke(app, ["playlist", "view", str(playlist_id), "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository", "mock_playlist_repository")
class TestPlaylistViewLogic:
    TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.view"

    async def test__user_not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None
        playlist_id = uuid.uuid4()

        with pytest.raises(UserNotFoundError):
            await playlist_view_logic(email="test@example.com", playlist_id=playlist_id)

    async def test__playlist_not_found(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_playlist_repository: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user
        mock_playlist_repository.get.return_value = None
        playlist_id = uuid.uuid4()

        with pytest.raises(PlaylistNotFoundError):
            await playlist_view_logic(email=user.email, playlist_id=playlist_id)

    async def test__nominal_with_tracks_with_score(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_playlist_repository: mock.AsyncMock,
    ) -> None:
        track_with_score = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist"]), score=8)
        track_without_score = UserTrackFactory.build(track=TrackFactory.build(artists=["Other"]), score=None)
        playlist = PlaylistFactory.build(tracks=[track_with_score, track_without_score])
        mock_user_repository.get_by_email.return_value = user
        mock_playlist_repository.get.return_value = playlist

        result = await playlist_view_logic(email=user.email, playlist_id=playlist.id)

        assert result == playlist
        mock_playlist_repository.get.assert_awaited_once_with(user.id, playlist.id)
