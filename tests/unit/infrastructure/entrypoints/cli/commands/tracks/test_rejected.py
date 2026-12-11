from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.value_objects.track import TrackRejectionFactory
from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.tracks.rejected"


class TestTracksRejectedParserCommand:
    @pytest.fixture(autouse=True)
    def mock_tracks_rejected_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.tracks_rejected_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = []
            yield patched

    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["tracks", "rejected", "--email", "notanemail"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "Invalid value for '--email'" in output

    def test__limit__zero(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["tracks", "rejected", "--email", "test@example.com", "--limit", "0"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "Invalid value for '--limit'" in output

    def test__limit__parsed(self, mock_tracks_rejected_logic: mock.AsyncMock, runner: CliRunner) -> None:
        result = runner.invoke(app, ["tracks", "rejected", "--email", "test@example.com", "--limit", "5"])
        assert result.exit_code == 0
        mock_tracks_rejected_logic.assert_awaited_once_with(email="test@example.com", limit=5)


class TestTracksRejectedCommand:
    @pytest.fixture(autouse=True)
    def mock_tracks_rejected_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.tracks_rejected_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__no_rejected_tracks(self, mock_tracks_rejected_logic: mock.AsyncMock, runner: CliRunner) -> None:
        mock_tracks_rejected_logic.return_value = []
        result = runner.invoke(app, ["tracks", "rejected", "--email", "test@example.com"])
        assert result.exit_code == 0
        assert "No rejected tracks found." in result.output

    def test__with_tracks_table(self, mock_tracks_rejected_logic: mock.AsyncMock, runner: CliRunner) -> None:
        rejection = TrackRejectionFactory.build(
            track=TrackFactory.build(name="Song A", artists=["Artist X"]), skips=17, days=13
        )
        mock_tracks_rejected_logic.return_value = [rejection]

        result = runner.invoke(app, ["tracks", "rejected", "--email", "test@example.com"])

        assert result.exit_code == 0
        assert "Rejected Tracks" in result.output
        assert "Artist X" in result.output
        assert "Song A" in result.output
        assert "17" in result.output
        assert "13" in result.output

    def test__user_not_found(
        self,
        mock_tracks_rejected_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_tracks_rejected_logic.side_effect = UserNotFoundError()
        result = runner.invoke(app, ["tracks", "rejected", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.output)
        assert "User not found with email: test@example.com" in output

    def test__generic_exception(
        self,
        mock_tracks_rejected_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_tracks_rejected_logic.side_effect = Exception("Boom")
        result = runner.invoke(app, ["tracks", "rejected", "--email", "test@example.com"])
        assert result.exit_code != 0
        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output
