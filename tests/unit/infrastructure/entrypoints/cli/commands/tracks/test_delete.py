import uuid
from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
import typer
from typer.testing import CliRunner

from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.tracks.delete import TracksDeleteResult
from museflow.infrastructure.entrypoints.cli.commands.tracks.delete import tracks_delete_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.entities.track import UserTrackFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.tracks.delete"


class TestTracksDeleteParserCommand:
    @pytest.fixture(autouse=True)
    def mock_tracks_delete_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.tracks_delete_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = TracksDeleteResult()
            yield patched

    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["tracks", "delete", "--email", "notanemail", "--artist", "X"])
        assert result.exit_code != 0
        assert "An email address must have an @-sign" in clean_typer_text(result.output)

    # A byte that is not UTF-8 reaches the command as a lone surrogate
    @pytest.mark.parametrize("option", ["--artist", "--name"])
    def test__filter__broken_character(self, runner: CliRunner, option: str, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com", option, "Some\udcff"])

        assert result.exit_code != 0
        assert (
            f"Invalid value for '{option}': Text should not contain a NUL or a broken character"
            in clean_typer_text(result.output)
        )

    def test__no_filters__fails(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com"])
        assert result.exit_code != 0
        assert "--id, --artist or --name" in clean_typer_text(result.output)

    @pytest.mark.parametrize(
        "options",
        [["--artist", "X"], ["--name", "X"], ["--source", "history"], ["--purge"]],
        ids=["artist", "name", "source", "purge"],
    )
    def test__id__with_filters__fails(
        self,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
        options: list[str],
    ) -> None:
        result = runner.invoke(
            app, ["tracks", "delete", "--email", "test@example.com", "--id", str(uuid.uuid4()), *options]
        )
        assert result.exit_code != 0
        assert "--id deletes one track" in clean_typer_text(result.output)

    def test__id__with_provider(self, runner: CliRunner, mock_tracks_delete_logic: mock.AsyncMock) -> None:
        track_id = uuid.uuid4()

        result = runner.invoke(
            app,
            ["tracks", "delete", "--email", "test@example.com", "--id", str(track_id), "--provider", "spotify"],
        )

        assert result.exit_code == 0
        assert mock_tracks_delete_logic.call_args.kwargs["track_id"] == track_id
        assert mock_tracks_delete_logic.call_args.kwargs["provider"] == MusicProvider.SPOTIFY

    @pytest.mark.parametrize("option", ["--artist", "--name"])
    def test__purge__with_artist_or_name__fails(
        self,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
        option: str,
    ) -> None:
        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com", "--purge", option, "X"])
        assert result.exit_code != 0
        assert "can't be combined with --artist or --name" in clean_typer_text(result.output)

    def test__source__invalid(self, runner: CliRunner) -> None:
        result = runner.invoke(
            app, ["tracks", "delete", "--email", "test@example.com", "--artist", "X", "--source", "bad"]
        )
        assert result.exit_code != 0

    def test__provider__invalid(self, runner: CliRunner) -> None:
        result = runner.invoke(
            app, ["tracks", "delete", "--email", "test@example.com", "--artist", "X", "--provider", "bad"]
        )
        assert result.exit_code != 0


class TestTracksDeleteCommand:
    @pytest.fixture(autouse=True)
    def mock_tracks_delete_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.tracks_delete_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = TracksDeleteResult(deleted_count=3)
            yield patched

    def test__nominal(self, runner: CliRunner, mock_tracks_delete_logic: mock.AsyncMock) -> None:
        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com", "--artist", "X", "--yes"])
        assert result.exit_code == 0
        assert "Deleted 3 track(s) of test@example.com." in result.output
        mock_tracks_delete_logic.assert_called_once()

    def test__no_tracks__early_exit(self, runner: CliRunner, mock_tracks_delete_logic: mock.AsyncMock) -> None:
        mock_tracks_delete_logic.return_value = TracksDeleteResult(no_tracks=True)
        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com", "--artist", "X", "--yes"])
        assert result.exit_code == 0
        assert "No tracks found" in result.output

    def test__user_not_found(
        self,
        runner: CliRunner,
        mock_tracks_delete_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_tracks_delete_logic.side_effect = UserNotFoundError()
        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com", "--artist", "X", "--yes"])
        assert result.exit_code != 0
        assert "User not found with email: test@example.com" in clean_typer_text(result.output)

    def test__exception(
        self,
        runner: CliRunner,
        mock_tracks_delete_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_tracks_delete_logic.side_effect = Exception("Boom")
        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com", "--artist", "X", "--yes"])
        assert result.exit_code != 0
        assert "Error: Boom" in clean_typer_text(result.stderr)

    def test__confirmation_declined(
        self,
        runner: CliRunner,
        mock_tracks_delete_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_tracks_delete_logic.side_effect = typer.Abort()

        result = runner.invoke(app, ["tracks", "delete", "--email", "test@example.com", "--artist", "X"])
        assert result.exit_code == 1

        output = clean_typer_text(result.output)
        assert "Aborted." in output
        assert "Error:" not in output


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository", "mock_track_repository")
class TestTracksDeleteLogic:
    TARGET_PATH: Final[str] = TARGET_PATH

    async def test__user_not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None
        with pytest.raises(UserNotFoundError):
            await tracks_delete_logic(email="unknown@example.com", artist="X", name=None, source=None, provider=None)

    async def test__no_tracks_found(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        mock_track_repository.search.return_value = []

        result = await tracks_delete_logic(
            email="test@example.com",
            artist="X",
            name=None,
            source=None,
            provider=None,
            yes=True,
        )

        assert result == TracksDeleteResult(no_tracks=True)
        mock_track_repository.delete.assert_not_awaited()

    async def test__filters__shows_the_tracks(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        mock_track_repository.search.return_value = [
            UserTrackFactory.build(track=TrackFactory.build(name="First Song", artists=["Some Artist"])),
            UserTrackFactory.build(track=TrackFactory.build(name="Second Song", artists=["Some Artist", "A Guest"])),
        ]
        mock_track_repository.delete.return_value = 2

        await tracks_delete_logic(
            email="test@example.com",
            artist="Some Artist",
            name="Song",
            source=None,
            provider=None,
            yes=True,
        )

        output = capsys.readouterr().out
        assert "Some Artist - First Song" in output
        assert "Some Artist, A Guest - Second Song" in output

    async def test__purge__no_track_list_shown(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        tracks: list[UserTrack] = UserTrackFactory.batch(size=3)
        mock_track_repository.search.return_value = tracks
        mock_track_repository.purge.return_value = 3

        result = await tracks_delete_logic(
            email="test@example.com",
            artist=None,
            name=None,
            source=None,
            provider=None,
            purge=True,
            yes=True,
        )

        assert result == TracksDeleteResult(deleted_count=3)
        mock_track_repository.delete.assert_not_awaited()
        output = capsys.readouterr().out
        for user_track in tracks:
            assert user_track.track.name not in output, f"Track {user_track.id} shown"

    async def test__purge__with_provider(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        user = mock_user_repository.get_by_email.return_value
        mock_track_repository.search.return_value = UserTrackFactory.batch(size=2)
        mock_track_repository.purge.return_value = 2

        await tracks_delete_logic(
            email="test@example.com",
            artist=None,
            name=None,
            source=None,
            provider=MusicProvider.SPOTIFY,
            purge=True,
            yes=True,
        )

        mock_track_repository.purge.assert_awaited_once_with(user_id=user.id, provider=MusicProvider.SPOTIFY)
        mock_track_repository.delete.assert_not_awaited()

    async def test__purge__with_source__deletes_the_ids(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        user = mock_user_repository.get_by_email.return_value
        tracks = UserTrackFactory.batch(size=2)
        mock_track_repository.search.return_value = tracks
        mock_track_repository.delete.return_value = 2

        result = await tracks_delete_logic(
            email="test@example.com",
            artist=None,
            name=None,
            source=TrackSource.HISTORY,
            provider=None,
            purge=True,
            yes=True,
        )

        assert result == TracksDeleteResult(deleted_count=2)
        mock_track_repository.purge.assert_not_awaited()
        mock_track_repository.delete.assert_awaited_once_with(
            user_id=user.id,
            user_track_ids=[user_track.id for user_track in tracks],
            provider=None,
        )

    async def test__confirmation_accepted(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        user = mock_user_repository.get_by_email.return_value
        tracks = UserTrackFactory.batch(size=2)
        mock_track_repository.search.return_value = tracks
        mock_track_repository.delete.return_value = 2
        mock_typer_confirm.return_value = True

        result = await tracks_delete_logic(
            email="test@example.com",
            artist="X",
            name=None,
            source=None,
            provider=None,
        )

        assert result == TracksDeleteResult(deleted_count=2)
        mock_typer_confirm.assert_called_once_with(
            typer.style("About to delete 2 track(s) of test@example.com. Continue?", fg=typer.colors.YELLOW),
            abort=True,
        )
        mock_track_repository.delete.assert_awaited_once_with(
            user_id=user.id,
            user_track_ids=[user_track.id for user_track in tracks],
            provider=None,
        )

    async def test__confirmation_declined__aborts(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        mock_track_repository.search.return_value = UserTrackFactory.batch(size=2)
        mock_typer_confirm.side_effect = typer.Abort()

        with pytest.raises(typer.Abort):
            await tracks_delete_logic(
                email="test@example.com",
                artist="X",
                name=None,
                source=None,
                provider=None,
            )

        mock_track_repository.delete.assert_not_awaited()
