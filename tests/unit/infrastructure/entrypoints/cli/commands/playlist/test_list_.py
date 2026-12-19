from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.domain.enums import PlaylistType
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist.list_ import playlist_list_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.playlist import PlaylistFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.list_"


class TestPlaylistListParserCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_list_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_list_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(self, runner: CliRunner) -> None:
        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com"])
        assert result.exit_code == 0

    def test__type(self, mock_playlist_list_logic: mock.AsyncMock, runner: CliRunner) -> None:
        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com", "--type", "explore"])
        assert result.exit_code == 0
        mock_playlist_list_logic.assert_awaited_once_with(email="test@example.com", type=PlaylistType.EXPLORE)

    def test__type__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com", "--type", "foo"])
        assert result.exit_code != 0
        assert "Invalid value for '--type'" in clean_typer_text(result.output)

    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "list", "--email", "notanemail"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "Invalid value for '--email'" in output


class TestPlaylistListCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_list_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_list_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__narrow_terminal__ids_kept_whole(
        self,
        mock_playlist_list_logic: mock.AsyncMock,
        runner: CliRunner,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("COLUMNS", "80")
        # Brackets in a title are text, not a style tag
        playlist = PlaylistFactory.build(title="[/b]")
        mock_playlist_list_logic.return_value = [playlist]

        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com"])
        assert result.exit_code == 0
        assert str(playlist.id) in result.output
        assert "[/b]" in result.output

    def test__user_not_found(
        self,
        mock_playlist_list_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_list_logic.side_effect = UserNotFoundError()

        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "User not found with email: test@example.com" in output

    def test__generic_exception(
        self,
        mock_playlist_list_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_list_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output

    def test__empty_playlists(self, mock_playlist_list_logic: mock.AsyncMock, runner: CliRunner) -> None:
        mock_playlist_list_logic.return_value = []

        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com"])
        assert result.exit_code == 0
        assert "No playlists found" in result.output

    def test__empty_playlists__type(self, mock_playlist_list_logic: mock.AsyncMock, runner: CliRunner) -> None:
        mock_playlist_list_logic.return_value = []

        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com", "--type", "explore"])
        assert result.exit_code == 0
        assert "No explore playlists found." in result.output

    def test__with_playlists(self, mock_playlist_list_logic: mock.AsyncMock, runner: CliRunner) -> None:
        mock_playlist_list_logic.return_value = [PlaylistFactory.build()]

        result = runner.invoke(app, ["playlist", "list", "--email", "test@example.com"])
        assert result.exit_code == 0
        assert "Playlists" in result.output


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository", "mock_playlist_repository")
class TestPlaylistListLogic:
    TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.list_"

    async def test__user_not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await playlist_list_logic(email="test@example.com")
