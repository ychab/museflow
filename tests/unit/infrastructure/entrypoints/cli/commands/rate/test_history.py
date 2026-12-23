from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
import typer
from typer.testing import CliRunner

from museflow.domain.entities.track import Track
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import ProviderNoActiveDeviceError
from museflow.domain.exceptions import ProviderPremiumRequiredError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.rate.history import RateHistoryResult
from museflow.infrastructure.entrypoints.cli.commands.rate.history import rate_history_logic
from museflow.infrastructure.entrypoints.cli.commands.rate.history import rate_history_reset_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.entities.track import UserTrackFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.rate.history"


class TestRateHistoryParserCommand:
    @pytest.fixture(autouse=True)
    def mock_rate_history_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.rate_history_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["rate", "history", "--email", "notanemail"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "Invalid value for '--email'" in output

    def test__play_provider__without_play(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(
            app,
            ["rate", "history", "--email", "test@example.com", "--play-provider", "spotify"],
        )
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "--play-provider requires --play" in output

    # A byte that is not UTF-8 reaches the command as a lone surrogate
    def test__artist__broken_character(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com", "--artist", "Some\udcff"])

        assert result.exit_code != 0
        assert "Invalid value for '--artist': Text should not contain a NUL or a broken character" in clean_typer_text(
            result.output
        )

    def test__limit__zero(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com", "--limit", "0"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "Invalid value for '--limit'" in output

    @pytest.mark.parametrize(
        ("extra_args", "expected_provider"),
        [
            pytest.param([], None, id="no_play"),
            pytest.param(["--play"], MusicProvider.SPOTIFY, id="play_defaults_to_spotify"),
            pytest.param(["--play", "--play-provider", "spotify"], MusicProvider.SPOTIFY, id="play_with_provider"),
        ],
    )
    def test__play_provider__resolved(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        extra_args: list[str],
        expected_provider: MusicProvider | None,
    ) -> None:
        mock_rate_history_logic.return_value = RateHistoryResult(no_tracks=True)

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com", *extra_args])

        assert result.exit_code == 0
        assert mock_rate_history_logic.await_args_list[0].kwargs["provider"] == expected_provider


class TestRateHistoryCommand:
    @pytest.fixture(autouse=True)
    def mock_rate_history_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.rate_history_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    @pytest.fixture(autouse=True)
    def mock_rate_history_reset_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.rate_history_reset_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__reset(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        mock_rate_history_reset_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_reset_logic.return_value = 5
        mock_rate_history_logic.return_value = RateHistoryResult(no_tracks=True)

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com", "--reset"], input="y\n")

        assert result.exit_code == 0
        mock_rate_history_reset_logic.assert_awaited_once_with(email="test@example.com")
        mock_rate_history_logic.assert_awaited_once()
        output = clean_typer_text(result.output)
        assert output.index("Reset 5 track(s).") < output.index("No unrated history tracks.")

    def test__reset__declined(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        mock_rate_history_reset_logic: mock.AsyncMock,
        runner: CliRunner,
    ) -> None:
        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com", "--reset"], input="n\n")

        assert result.exit_code == 1
        mock_rate_history_reset_logic.assert_not_awaited()
        mock_rate_history_logic.assert_not_awaited()

    def test__nominal(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_logic.return_value = RateHistoryResult(
            rated_count=2, blacklist_track_count=1, blacklist_artist_count=0
        )

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com"])

        assert result.exit_code == 0
        mock_rate_history_logic.assert_awaited_once()
        assert "Saved 2 rating(s)" in clean_typer_text(result.output)

    def test__no_tracks(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_logic.return_value = RateHistoryResult(no_tracks=True)

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com"])

        assert result.exit_code == 0
        assert "No unrated history tracks." in clean_typer_text(result.output)

    def test__user_not_found(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_logic.side_effect = UserNotFoundError()

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "User not found with email: test@example.com" in output

    def test__auth_token_not_found(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_logic.side_effect = ProviderAuthTokenNotFoundError("No Spotify auth token found.")

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com", "--play"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "No Spotify auth token found. Run 'museflow provider connect' first." in output

    def test__premium_required(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_logic.side_effect = ProviderPremiumRequiredError("Spotify Premium required")

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com", "--play"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "Spotify Premium required" in output

    def test__generic_exception(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output

    def test__aborted(
        self,
        mock_rate_history_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_rate_history_logic.side_effect = typer.Abort()

        result = runner.invoke(app, ["rate", "history", "--email", "test@example.com"])
        assert result.exit_code == 1
        output = clean_typer_text(result.output)
        assert "Aborted." in output
        assert "Error:" not in output


@pytest.mark.usefixtures("mock_wiring")
class TestRateHistoryResetLogic:
    TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.rate.history"

    async def test__user_not_found(
        self,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await rate_history_reset_logic(email="test@example.com")

        mock_track_repository.reset_score.assert_not_awaited()


@pytest.mark.usefixtures(
    "mock_wiring",
    "mock_user_repository",
    "mock_track_repository",
    "mock_blacklist_repository",
    "mock_build_provider_library",
)
class TestRateHistoryLogic:
    TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.rate.history"

    @pytest.fixture
    def mock_builtin_input(self) -> Iterable[mock.Mock]:
        with mock.patch("builtins.input") as patched:
            yield patched

    async def test__user_not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await rate_history_logic(email="test@example.com", limit=10)

    async def test__no_unrated_tracks(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = []

        result = await rate_history_logic(email=user.email, limit=10)

        mock_track_repository.rate.assert_not_awaited()
        assert result.no_tracks is True

    async def test__nominal__rates_track(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist A"]))
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.return_value = "7"
        mock_typer_confirm.return_value = False

        result = await rate_history_logic(email=user.email, limit=10)

        mock_track_repository.rate.assert_awaited_once_with(user_id=user.id, user_track_id=user_track.id, score=7)
        assert result.rated_count == 1

    async def test__saves_each_answer_before_the_next_prompt(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
    ) -> None:
        first, second, third = UserTrackFactory.batch(3)
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [first, second, third]
        mock_typer_prompt.side_effect = ["8", "u", typer.Abort()]

        with pytest.raises(typer.Abort):
            await rate_history_logic(email=user.email, limit=10)

        mock_track_repository.rate.assert_awaited_once_with(user_id=user.id, user_track_id=first.id, score=8)
        mock_track_repository.skip_rating.assert_awaited_once_with(user_id=user.id, user_track_id=second.id)

    async def test__skips_track_on_s_input(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build()
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.return_value = "s"

        await rate_history_logic(email=user.email, limit=10)

        mock_track_repository.rate.assert_not_awaited()

    async def test__re_prompts_on_invalid_input(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build()
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.side_effect = ["abc", "s"]

        await rate_history_logic(email=user.email, limit=10)

        assert mock_typer_prompt.call_count == 2
        mock_track_repository.rate.assert_not_awaited()

    async def test__re_prompts_on_out_of_range_score(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build()
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.side_effect = ["15", "s"]

        await rate_history_logic(email=user.email, limit=10)

        assert mock_typer_prompt.call_count == 2
        mock_track_repository.rate.assert_not_awaited()

    async def test__blacklists_both_on_low_score(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_blacklist_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist A"]))
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.return_value = "2"
        mock_typer_confirm.side_effect = [True, True]

        await rate_history_logic(email=user.email, limit=10)

        mock_blacklist_repository.add_track.assert_awaited_once_with(
            user_id=user.id, name=user_track.track.name, artist_name="Artist A"
        )
        mock_blacklist_repository.add_artist.assert_awaited_once_with(user_id=user.id, artist_name="Artist A")

    async def test__no_blacklist_when_user_declines(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_blacklist_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist A"]))
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.return_value = "2"
        mock_typer_confirm.side_effect = [False, False]

        await rate_history_logic(email=user.email, limit=10)

        mock_blacklist_repository.add_track.assert_not_awaited()
        mock_blacklist_repository.add_artist.assert_not_awaited()

    async def test__play__provider_failed__still_rated(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        user_track = UserTrackFactory.build()
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_track_repository.search.return_value = [user_track]
        mock_provider_library.play_track.side_effect = ProviderRequestError("Spotify timed out")
        mock_typer_prompt.return_value = "7"

        await rate_history_logic(email=user.email, limit=10, provider=MusicProvider.SPOTIFY)

        assert "Not played: Spotify timed out" in capsys.readouterr().out
        mock_track_repository.rate.assert_awaited_once_with(user_id=user.id, user_track_id=user_track.id, score=7)

    async def test__play__pause_failed__ratings_kept(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        user_track = UserTrackFactory.build()
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_track_repository.search.return_value = [user_track]
        mock_provider_library.pause_playback.side_effect = ProviderNoActiveDeviceError()
        mock_typer_prompt.return_value = "7"
        mock_typer_confirm.return_value = False

        result = await rate_history_logic(email=user.email, limit=10, provider=MusicProvider.SPOTIFY)

        assert result.rated_count == 1
        assert "Playback not paused: pause it on your device." in capsys.readouterr().out

    async def test__play__premium_required__raises(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
    ) -> None:
        user_track = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist A"]))
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_track_repository.search.return_value = [user_track]
        mock_provider_library.play_track.side_effect = ProviderPremiumRequiredError()

        with pytest.raises(ProviderPremiumRequiredError):
            await rate_history_logic(email=user.email, limit=10, provider=MusicProvider.SPOTIFY)

        mock_track_repository.rate.assert_not_awaited()

    async def test__play__no_active_device__retry_succeeds(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
        mock_builtin_input: mock.Mock,
        mock_typer_prompt: mock.Mock,
        mock_typer_confirm: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build(track=TrackFactory.build(artists=["Artist A"]))
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_track_repository.search.return_value = [user_track]
        mock_provider_library.play_track.side_effect = [ProviderNoActiveDeviceError(), mock.DEFAULT]
        mock_typer_prompt.return_value = "7"
        mock_typer_confirm.return_value = False

        await rate_history_logic(email=user.email, limit=10, provider=MusicProvider.SPOTIFY)

        assert mock_provider_library.play_track.await_count == 2
        mock_track_repository.rate.assert_awaited_once_with(user_id=user.id, user_track_id=user_track.id, score=7)

    async def test__artist_filter__passes_to_repository(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = []

        await rate_history_logic(email=user.email, limit=10, artist="Radiohead")

        mock_track_repository.get_list.assert_awaited_once_with(
            user_id=user.id,
            source=TrackSource.HISTORY,
            unrated_only=True,
            exclude_rating_skipped=True,
            order=mock.ANY,
            offset=0,
            limit=10,
            artist_name="Radiohead",
        )

    async def test__play__no_active_device__retry_fails__stops_loop(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
        mock_builtin_input: mock.Mock,
    ) -> None:
        tracks = [UserTrackFactory.build(), UserTrackFactory.build()]
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = tracks
        mock_track_repository.search.return_value = tracks
        mock_provider_library.play_track.side_effect = [
            ProviderNoActiveDeviceError(),
            ProviderNoActiveDeviceError(),
        ]

        await rate_history_logic(email=user.email, limit=10, provider=MusicProvider.SPOTIFY)

        assert mock_provider_library.play_track.await_count == 2
        mock_provider_library.pause_playback.assert_not_awaited()
        mock_track_repository.rate.assert_not_awaited()

    async def test__play__track_not_linked__still_rated(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_provider_library: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        track = mock.MagicMock(spec=Track)
        track.get_provider_id.return_value = None
        user_track = UserTrackFactory.build(track=track)
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_track_repository.search.return_value = [user_track]
        mock_typer_prompt.return_value = "7"

        await rate_history_logic(email=user.email, limit=10, provider=MusicProvider.SPOTIFY)

        mock_provider_library.play_track.assert_not_awaited()
        assert "Not linked to the provider: not played." in capsys.readouterr().out
        mock_track_repository.rate.assert_awaited_once_with(user_id=user.id, user_track_id=user_track.id, score=7)

    async def test__u_key__skips_rating(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build()
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.return_value = "u"

        result = await rate_history_logic(email=user.email, limit=10)

        mock_track_repository.skip_rating.assert_awaited_once_with(user_id=user.id, user_track_id=user_track.id)
        mock_track_repository.rate.assert_not_awaited()
        assert result.rating_skipped_count == 1

    async def test__u_key__case_insensitive(
        self,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_track_repository: mock.AsyncMock,
        mock_typer_prompt: mock.Mock,
    ) -> None:
        user_track = UserTrackFactory.build()
        mock_user_repository.get_by_email.return_value = user
        mock_track_repository.get_list.return_value = [user_track]
        mock_typer_prompt.return_value = "U"

        result = await rate_history_logic(email=user.email, limit=10)

        mock_track_repository.skip_rating.assert_awaited_once_with(user_id=user.id, user_track_id=user_track.id)
        mock_track_repository.rate.assert_not_awaited()
        assert result.rating_skipped_count == 1
