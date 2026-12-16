from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.application.outputs.playlist import PlaylistQualityGroup
from museflow.application.outputs.playlist import PlaylistQualitySummary
from museflow.application.outputs.playlist import PlaylistQualityTotals
from museflow.domain.enums import PlaylistQualityGroupBy
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.playlist.quality import playlist_quality_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.playlist.quality"


class TestPlaylistQualityParserCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_quality_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_quality_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = PlaylistQualitySummary(groups=[], total=PlaylistQualityTotals())
            yield patched

    def test__defaults(self, runner: CliRunner, mock_playlist_quality_logic: mock.AsyncMock) -> None:
        result = runner.invoke(app, ["playlist", "quality"])

        assert result.exit_code == 0
        mock_playlist_quality_logic.assert_awaited_once_with(email=None, group_by=[PlaylistQualityGroupBy.MODEL])

    def test__options(self, runner: CliRunner, mock_playlist_quality_logic: mock.AsyncMock) -> None:
        result = runner.invoke(
            app, ["playlist", "quality", "--email", "test@example.com", "--by", "type", "--by", "focus"]
        )

        assert result.exit_code == 0
        mock_playlist_quality_logic.assert_awaited_once_with(
            email="test@example.com", group_by=[PlaylistQualityGroupBy.TYPE, PlaylistQualityGroupBy.FOCUS]
        )

    def test__by__repeated(
        self,
        runner: CliRunner,
        mock_playlist_quality_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["playlist", "quality", "--by", "model", "--by", "model"])

        assert result.exit_code != 0
        assert "each --by may only be given once" in clean_typer_text(result.output)
        mock_playlist_quality_logic.assert_not_awaited()

    def test__by__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["playlist", "quality", "--by", "day"])

        assert result.exit_code != 0
        assert "Invalid value for '--by'" in clean_typer_text(result.output)


class TestPlaylistQualityCommand:
    @pytest.fixture(autouse=True)
    def mock_playlist_quality_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.playlist_quality_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = PlaylistQualitySummary(groups=[], total=PlaylistQualityTotals())
            yield patched

    def test__empty(self, runner: CliRunner) -> None:
        result = runner.invoke(app, ["playlist", "quality"])

        assert result.exit_code == 0
        assert "No discovery nor exploration playlist yet." in result.output

    def test__groups(
        self,
        runner: CliRunner,
        mock_playlist_quality_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_quality_logic.return_value = PlaylistQualitySummary(
            groups=[
                PlaylistQualityGroup(
                    values=["discovery", "expansion"],
                    totals=PlaylistQualityTotals(
                        playlists=5, verdicts=4, verdicts_up=3, tracks_count=50, rated_count=20, rated_sum=130
                    ),
                ),
                PlaylistQualityGroup(values=["explore", None], totals=PlaylistQualityTotals(playlists=1)),
            ],
            total=PlaylistQualityTotals(
                playlists=6, verdicts=4, verdicts_up=3, tracks_count=80, rated_count=20, rated_sum=130
            ),
        )

        result = runner.invoke(app, ["playlist", "quality", "--by", "type", "--by", "focus"])

        assert result.exit_code == 0
        output = clean_typer_text(result.output)
        assert "discovery expansion 5 4 75% 6.5 40%" in output
        assert "explore (none) 1 0 — — —" in output
        assert "Total 6 4 75% 6.5 25%" in output

    def test__user_not_found(
        self,
        runner: CliRunner,
        mock_playlist_quality_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_quality_logic.side_effect = UserNotFoundError()

        result = runner.invoke(app, ["playlist", "quality", "--email", "test@example.com"])

        assert result.exit_code != 0
        assert "User not found with email: test@example.com" in clean_typer_text(result.output)

    def test__exceptions(
        self,
        runner: CliRunner,
        mock_playlist_quality_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_playlist_quality_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["playlist", "quality"])

        assert result.exit_code != 0
        assert "Error: Boom" in clean_typer_text(result.stderr)


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository")
class TestPlaylistQualityLogic:
    TARGET_PATH: Final[str] = TARGET_PATH

    async def test__user_not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await playlist_quality_logic(email="unknown@example.com", group_by=[PlaylistQualityGroupBy.MODEL])
