from collections.abc import Iterable
from typing import Any
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.application.inputs.playlist import CreateHistoryPlaylistConfigInput
from museflow.application.use_cases.playlist_history_create import CreateHistoryPlaylistResult
from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import PlaylistNoTracksError
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist.history import playlist_history_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.playlist import PlaylistFactory
from tests.unit.factories.entities.track import UserTrackFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.history"


class TestPlaylistHistoryParserCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_history_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_history_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = CreateHistoryPlaylistResult(playlist=PlaylistFactory.build(tracks=[]), tracks=[])
            yield patched

    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "notanemail"])
        assert result.exit_code != 0
        assert "An email address must have an @-sign" in clean_typer_text(result.output)

    def test__provider__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--provider", "foo"])
        assert result.exit_code != 0
        assert "Invalid value for '--provider'" in clean_typer_text(result.output)

    @pytest.mark.parametrize(
        ("score_min", "expected_msg"),
        [
            pytest.param(
                -1, "Invalid value for '--score-min': Input should be greater than or equal to 0", id="below_min"
            ),
            pytest.param(
                11, "Invalid value for '--score-min': Input should be less than or equal to 10", id="above_max"
            ),
        ],
    )
    def test__score_min__out_of_range(
        self,
        runner: CliRunner,
        score_min: Any,
        expected_msg: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--score-min", score_min])
        assert result.exit_code != 0
        assert expected_msg in clean_typer_text(result.output)

    @pytest.mark.parametrize(
        ("score_max", "expected_msg"),
        [
            pytest.param(
                -1, "Invalid value for '--score-max': Input should be greater than or equal to 0", id="below_min"
            ),
            pytest.param(
                11, "Invalid value for '--score-max': Input should be less than or equal to 10", id="above_max"
            ),
        ],
    )
    def test__score_max__out_of_range(
        self,
        runner: CliRunner,
        score_max: Any,
        expected_msg: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--score-max", score_max])
        assert result.exit_code != 0
        assert expected_msg in clean_typer_text(result.output)

    def test__limit__below_min(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--limit", "0"])
        assert result.exit_code != 0
        assert "Invalid value for '--limit': Input should be greater than or equal to 1" in clean_typer_text(
            result.output
        )

    def test__title__passed_to_config(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(
            app,
            ["playlist", "history", "--email", "test@example.com", "--title", "My Mix"],
        )
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.title == "My Mix"

    # A byte that is not UTF-8 reaches the command as a lone surrogate
    def test__artist__broken_character(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--artist", "Some\udcff"])

        assert result.exit_code != 0
        assert "Invalid value for '--artist': Text should not contain a NUL or a broken character" in clean_typer_text(
            result.output
        )

    def test__title__too_long(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--title", "x" * 513])
        assert result.exit_code != 0
        assert "Invalid value for '--title'" in clean_typer_text(result.output)

    def test__genre__invalid__fails(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--genre", "foobar"])
        assert result.exit_code != 0
        assert "Invalid value for '--genre'" in clean_typer_text(result.output)

    def test__mood__invalid__fails(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--mood", "foobar"])
        assert result.exit_code != 0
        assert "Invalid value for '--mood'" in clean_typer_text(result.output)

    def test__locale__invalid__fails(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--locale", "french"])
        assert result.exit_code != 0
        assert "Locale must be a 2-letter ISO 639-1 code, got 'french'" in clean_typer_text(result.output)

    def test__genre__valid__passed_to_config(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--genre", "hip-hop"])
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.genres == [GenreTag.HIP_HOP]

    def test__mood__valid__passed_to_config(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--mood", "chill"])
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.moods == [MoodTag.CHILL]

    def test__multiple_genres__passed_to_config(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(
            app,
            ["playlist", "history", "--email", "test@example.com", "--genre", "hip-hop", "--genre", "rock"],
        )
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.genres == [GenreTag.HIP_HOP, GenreTag.ROCK]

    def test__locale__valid__passed_to_config(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--locale", "fr"])
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.locales == ["fr"]

    def test__locale__uppercase__normalized_lowercase(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--locale", "FR"])
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.locales == ["fr"]

    def test__multiple_locales__passed_to_config(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(
            app,
            ["playlist", "history", "--email", "test@example.com", "--locale", "fr", "--locale", "en"],
        )
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.locales == ["fr", "en"]

    def test__score_min_greater_than_score_max__fails(
        self,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(
            app,
            ["playlist", "history", "--email", "test@example.com", "--score-min", "8", "--score-max", "2"],
        )
        assert result.exit_code != 0
        assert "--score-min cannot be greater than --score-max" in clean_typer_text(result.output)

    @pytest.mark.parametrize(
        ("flag", "value"),
        [
            pytest.param("--played-first-min", "notadate", id="played_first_min__bad_format"),
            pytest.param("--played-last-min", "2026/06/01", id="played_last_min__bad_format"),
        ],
    )
    def test__date_option__invalid_format__fails(
        self,
        runner: CliRunner,
        flag: str,
        value: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", flag, value])
        assert result.exit_code != 0
        assert "Date must be in YYYY-MM-DD format" in clean_typer_text(result.output)

    def test__played_first_min_after_max__fails(
        self,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(
            app,
            [
                "playlist",
                "history",
                "--email",
                "test@example.com",
                "--played-first-min",
                "2026-12-01",
                "--played-first-max",
                "2026-01-01",
            ],
        )
        assert result.exit_code != 0
        assert "--played-first-min cannot be after --played-first-max" in clean_typer_text(result.output)

    def test__dry_run__passed_to_config(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--dry-run"])
        assert result.exit_code == 0
        config = mock_playlist_history_logic.call_args.kwargs["config"]
        assert config.dry_run is True

    def test__played_last_min_after_max__fails(
        self,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(
            app,
            [
                "playlist",
                "history",
                "--email",
                "test@example.com",
                "--played-last-min",
                "2026-12-01",
                "--played-last-max",
                "2026-01-01",
            ],
        )
        assert result.exit_code != 0
        assert "--played-last-min cannot be after --played-last-max" in clean_typer_text(result.output)


class TestPlaylistHistoryCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_history_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_history_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__user_not_found(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_history_logic.side_effect = UserNotFoundError()
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com"])
        assert result.exit_code != 0
        assert "User not found with email: test@example.com" in clean_typer_text(result.stderr)

    def test__auth_token_not_found(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_history_logic.side_effect = ProviderAuthTokenNotFoundError()
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "Auth token not found with email: test@example.com. Did you forget to connect?" in output

    def test__no_tracks_found(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_history_logic.side_effect = PlaylistNoTracksError()
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "No history tracks matched the given filters." in output

    def test__generic_exception(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_history_logic.side_effect = Exception("Boom")
        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com"])
        assert result.exit_code != 0
        assert "Error: Boom" in clean_typer_text(result.stderr)

    def test__output__playlist_created(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        user_track = UserTrackFactory.build(played_count=7)
        playlist = PlaylistFactory.build(title="History Playlist", tracks=[user_track])
        mock_playlist_history_logic.return_value = CreateHistoryPlaylistResult(playlist=playlist, tracks=[user_track])

        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com"])
        assert result.exit_code == 0

        output = clean_typer_text(result.stdout)
        assert "Successfully saved into playlist 'History Playlist'!" in output
        assert "--email" not in output
        assert f"Saved playlist ID: {playlist.id}" in output

    def test__output__score_column_shown(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        track_scored = UserTrackFactory.build(score=8)
        track_unscored = UserTrackFactory.build(score=None)
        playlist = PlaylistFactory.build(tracks=[track_scored, track_unscored])
        mock_playlist_history_logic.return_value = CreateHistoryPlaylistResult(
            playlist=playlist, tracks=[track_scored, track_unscored]
        )

        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com"])
        assert result.exit_code == 0

        output = clean_typer_text(result.stdout)
        assert "Score" in output
        assert "8" in output
        assert "-" in output

    def test__output__group_by_artists__header_shown(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        playlist = PlaylistFactory.build(tracks=[])
        mock_playlist_history_logic.return_value = CreateHistoryPlaylistResult(playlist=playlist, tracks=[])

        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--group-by-artists"])
        assert result.exit_code == 0
        assert "Tracks are grouped by primary artist." in clean_typer_text(result.stdout)

    def test__output__dry_run__no_playlist_created(
        self,
        mock_playlist_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        user_track = UserTrackFactory.build(played_count=7)
        mock_playlist_history_logic.return_value = CreateHistoryPlaylistResult(playlist=None, tracks=[user_track])

        result = runner.invoke(app, ["playlist", "history", "--email", "test@example.com", "--dry-run"])
        assert result.exit_code == 0

        output = clean_typer_text(result.stdout)
        assert "Tracks matched (dry mode)" in output
        assert "Tracks matched but playlist not created (dry-run mode)" in output
        assert "Saved playlist ID" not in output


@pytest.mark.usefixtures(
    "mock_wiring",
    "mock_user_repository",
    "mock_track_repository",
    "mock_playlist_repository",
    "mock_build_provider_library",
)
class TestPlaylistHistoryLogic:
    TARGET_PATH: Final[str] = TARGET_PATH

    @pytest.fixture
    def mock_history_use_case(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.create_history_playlist", new_callable=mock.AsyncMock) as patched:
            yield patched

    async def test__user_not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await playlist_history_logic(
                email="unknown@example.com",
                provider=MusicProvider.SPOTIFY,
                config=CreateHistoryPlaylistConfigInput(),
            )

    async def test__dry_run__no_provider_library(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_history_use_case: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user
        expected = CreateHistoryPlaylistResult(playlist=None, tracks=[UserTrackFactory.build()])
        mock_history_use_case.return_value = expected

        result = await playlist_history_logic(
            email=user.email,
            provider=MusicProvider.SPOTIFY,
            config=CreateHistoryPlaylistConfigInput(dry_run=True),
        )

        assert result == expected
        assert mock_history_use_case.call_args.kwargs["provider_library"] is None
