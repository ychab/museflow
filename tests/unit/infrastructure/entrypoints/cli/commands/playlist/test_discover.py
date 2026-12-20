from collections.abc import Iterable
from typing import Any
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistConfigInput
from museflow.application.outputs.progress import StrategyChosen
from museflow.application.use_cases.playlist_discovery_create import CreateDiscoveryPlaylistResult
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import DiscoveryTrackNoNewError
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist.discover import playlist_discover_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.playlist import PlaylistFactory
from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.value_objects.discovery import ArtistSuggestedFactory
from tests.unit.factories.value_objects.discovery import DiscoveryArtistStrategyFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner
from tests.unit.infrastructure.entrypoints.cli.conftest import spend

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.discover"


class TestPlaylistDiscoverParserCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_discover_logic(self) -> Iterable[mock.AsyncMock]:
        target_path = f"{TARGET_PATH}.playlist_discover_logic"
        strategy = DiscoveryArtistStrategyFactory.build()

        with mock.patch(target_path, autospec=True) as patched:
            patched.return_value = CreateDiscoveryPlaylistResult(
                playlist=None, title="Slow Night Grooves", strategy=strategy, tracks=[]
            )
            yield patched

    def test__nominal(self, mock_playlist_discover_logic: mock.AsyncMock, runner: CliRunner) -> None:
        # fmt: off
        result = runner.invoke(
            app,
            [
                "playlist", "discover", "lo-fi jazz and soul for focus",
                "--email", "test@example.com",
                "--provider", MusicProvider.SPOTIFY,
                "--focus", DiscoveryFocus.EXPANSION,
                "--title", "Friday night",
                "--limit", "15",
            ],
        )
        # fmt: on
        assert result.exit_code == 0

        config = mock_playlist_discover_logic.call_args.kwargs["config"]
        assert config.prompt == "lo-fi jazz and soul for focus"
        assert config.focus == DiscoveryFocus.EXPANSION
        assert config.title == "Friday night"
        assert config.playlist_limit == 15
        assert config.advisor_limit == 23
        assert config.artist_tracks_pages == 2
        assert config.requested_artist_tracks_pages == 10

    def test__prompt__omitted(self, mock_playlist_discover_logic: mock.AsyncMock, runner: CliRunner) -> None:
        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code == 0

        config = mock_playlist_discover_logic.call_args.kwargs["config"]
        assert config.prompt is None
        assert config.focus == DiscoveryFocus.EXPANSION

    def test__model__passed_to_logic(self, mock_playlist_discover_logic: mock.AsyncMock, runner: CliRunner) -> None:
        runner.invoke(app, ["playlist", "discover", "--email", "test@example.com", "--model", "openai/gpt-5-mini"])

        mock_playlist_discover_logic.assert_called_once()
        assert mock_playlist_discover_logic.call_args.kwargs["model"] == "openai/gpt-5-mini"

    @pytest.mark.parametrize(
        ("email", "expected_msg"),
        [
            pytest.param(
                "testtest.com",
                "An email address must have an @-sign",
                id="missing_@",
            ),
            pytest.param(
                "test@test",
                "The part after the @-sign is not valid. It should have a period",
                id="missing_dot",
            ),
        ],
    )
    def test__email__invalid(
        self,
        runner: CliRunner,
        email: str,
        expected_msg: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "discover", "--email", email])
        assert result.exit_code != 0

        output = clean_typer_text(result.output)
        assert f"Invalid value for '--email': value is not a valid email address: {expected_msg}" in output

    def test__provider__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(
            app,
            ["playlist", "discover", "--email", "test@example.com", "--provider", "foo"],
        )
        assert result.exit_code != 0

        output = clean_typer_text(result.output)
        assert "Invalid value for '--provider': Value error, 'foo' is not one of" in output

    @pytest.mark.parametrize(
        ("prompt", "expected_msg"),
        [
            pytest.param("  ", "String should have at least 1 character", id="blank"),
            pytest.param("x" * 501, "String should have at most 500 characters", id="too_long"),
        ],
    )
    def test__prompt__invalid(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        prompt: str,
        expected_msg: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "discover", prompt, "--email", "test@example.com"])

        assert result.exit_code != 0
        assert expected_msg in clean_typer_text(result.output)
        mock_playlist_discover_logic.assert_not_called()

    def test__title__too_long(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com", "--title", "x" * 513])
        assert result.exit_code != 0
        assert "Invalid value for '--title'" in clean_typer_text(result.output)

    def test__focus__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(
            app,
            ["playlist", "discover", "--email", "test@example.com", "--focus", "foo"],
        )
        assert result.exit_code != 0

        output = clean_typer_text(result.output)
        choices = ", ".join([f"'{focus}'" for focus in DiscoveryFocus])
        assert f"Invalid value for '--focus': Value error, 'foo' is not one of {choices}" in output

    @pytest.mark.parametrize(
        ("limit", "expected_msg"),
        [
            pytest.param(0, "Invalid value for '--limit': Input should be greater than or equal to 1", id="zero"),
            pytest.param(
                -5, "Invalid value for '--limit': Input should be greater than or equal to 1", id="min_exceed"
            ),
            pytest.param(31, "Invalid value for '--limit': Input should be less than or equal to 30", id="max_exceed"),
            pytest.param("foo", "Invalid value for '--limit': Input should be a valid integer", id="string"),
        ],
    )
    def test__limit__invalid(
        self,
        runner: CliRunner,
        limit: Any,
        expected_msg: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(
            app,
            ["playlist", "discover", "--email", "test@example.com", "--limit", limit],
        )
        assert result.exit_code != 0

        output = clean_typer_text(result.output)
        assert expected_msg in output

    def test__name__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com", "--name", "not a slug"])

        assert result.exit_code != 0
        assert "Invalid value for '--name': letters, digits, '-' and '_' only" in clean_typer_text(result.output)


class TestPlaylistDiscoverCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_discover_logic(self) -> Iterable[mock.Mock]:
        target_path = f"{TARGET_PATH}.playlist_discover_logic"
        with mock.patch(target_path, new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__user_not_found(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_discover_logic.side_effect = UserNotFoundError()

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "User not found with email: test@example.com" in output

    def test__auth_token_not_found(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_discover_logic.side_effect = ProviderAuthTokenNotFoundError()

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "Auth token not found with email: test@example.com. Did you forget to connect?" in output

    def test__usage__printed_after_the_tracks(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        strategy = DiscoveryArtistStrategyFactory.build()

        async def discover(**kwargs: Any) -> CreateDiscoveryPlaylistResult:
            spend(kwargs["meter"])
            return CreateDiscoveryPlaylistResult(
                playlist=None, title="Slow Night Grooves", strategy=strategy, tracks=[]
            )

        mock_playlist_discover_logic.side_effect = discover

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com", "--dry-run"])
        assert result.exit_code == 0
        # One line by default: the table is for --verbose
        assert result.output.index("Dry run") < result.output.index("LLM call(s) · $0.0123")
        assert "LLM usage" not in result.output

    def test__verbose__usage_table_printed(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        artist = ArtistSuggestedFactory.build(name="Nova Lane", sound="warm Rhodes")
        strategy = DiscoveryArtistStrategyFactory.build(artists=[artist])

        async def discover(**kwargs: Any) -> CreateDiscoveryPlaylistResult:
            spend(kwargs["meter"])
            await kwargs["progress"].publish(StrategyChosen(attempt=1, strategy=strategy))
            return CreateDiscoveryPlaylistResult(
                playlist=None, title="Slow Night Grooves", strategy=strategy, tracks=[]
            )

        mock_playlist_discover_logic.side_effect = discover

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com", "--dry-run", "--verbose"])
        assert result.exit_code == 0
        # The details of each step, then the table per step and model
        assert "Nova Lane" in result.stderr
        assert "warm Rhodes" in result.stderr
        assert "LLM usage" in result.output
        assert "$0.0123" in result.output

    def test__no_new_track__usage_printed(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        async def discover(**kwargs: Any) -> CreateDiscoveryPlaylistResult:
            spend(kwargs["meter"])
            raise DiscoveryTrackNoNewError()

        mock_playlist_discover_logic.side_effect = discover

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code == 1
        assert result.output.index("No new tracks found") < result.output.index("LLM call(s)")
        assert "$0.0123" in result.output

    def test__taste_profile_not_found(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_discover_logic.side_effect = TasteProfileNotFoundError()

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "No profile found. Run `museflow taste build --name <name>` first." in output

    def test__taste_profile_status_not_ready(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_discover_logic.side_effect = TasteProfileStatusNotReadyError()

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "Taste profile is still being built. Run `museflow taste build` to completion first." in output

    def test__no_track_new_found(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_discover_logic.side_effect = DiscoveryTrackNoNewError()

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "No new tracks found after all attempts" in output

    def test__output__exceptions(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_discover_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output

    def test__output__playlist_created(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        strategy = DiscoveryArtistStrategyFactory.build()
        playlist = PlaylistFactory.build(title="Friday night")

        track_with_album = TrackFactory.build()
        track_without_album = TrackFactory.build(album_name=None)
        mock_playlist_discover_logic.return_value = CreateDiscoveryPlaylistResult(
            playlist=playlist,
            title=playlist.title,
            strategy=strategy,
            tracks=[track_with_album, track_without_album],
        )

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com"])
        assert result.exit_code == 0

        output = clean_typer_text(result.stdout)
        assert strategy.reasoning in output
        assert "✓ Playlist Friday night · 2/10 tracks" in output
        assert f"View it: museflow playlist view {playlist.id}" in output
        assert "Rate tracks: museflow rate playlist" in output
        assert "--email" not in output
        assert "Only 2/10 tracks found: a broader prompt or another --focus usually finds more." in output

    def test__output__dry_run(
        self,
        mock_playlist_discover_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        strategy = DiscoveryArtistStrategyFactory.build()
        mock_playlist_discover_logic.return_value = CreateDiscoveryPlaylistResult(
            playlist=None, title="Slow Night Grooves", strategy=strategy, tracks=[]
        )

        result = runner.invoke(app, ["playlist", "discover", "--email", "test@example.com", "--dry-run"])
        assert result.exit_code == 0

        output = clean_typer_text(result.stdout)
        assert "Dry run: no playlist created · title: Slow Night Grooves" in output


@pytest.mark.usefixtures(
    "mock_wiring",
    "mock_user_repository",
    "mock_track_repository",
    "mock_taste_profile_repository",
    "mock_blacklist_repository",
    "mock_playlist_repository",
    "mock_build_provider_library",
)
class TestPlaylistDiscoverLogic:
    TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.discover"

    @pytest.fixture(autouse=True)
    def mock_advisor(self, mock_wiring: mock.MagicMock) -> mock.AsyncMock:
        client = mock.AsyncMock()
        mock_wiring.build_advisor.return_value.__aenter__.return_value = client
        return client

    async def test__user__not_found(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_progress: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await playlist_discover_logic(
                "test@example.com",
                provider=MusicProvider.SPOTIFY,
                config=CreateDiscoveryPlaylistConfigInput(),
                progress=mock_progress,
            )
