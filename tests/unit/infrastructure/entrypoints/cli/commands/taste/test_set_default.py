from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.taste.set_default import taste_set_default_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.taste.set_default"


class TestTasteSetDefaultParserCommand:
    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["taste", "set-default", "--email", "notanemail", "--name", "my-profile"])
        assert result.exit_code != 0
        assert "An email address must have an @-sign" in clean_typer_text(result.output)

    def test__name__missing(self, runner: CliRunner) -> None:
        result = runner.invoke(app, ["taste", "set-default", "--email", "test@example.com"])
        assert result.exit_code != 0

    def test__name__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["taste", "set-default", "--email", "test@example.com", "--name", "not a slug"])

        assert result.exit_code != 0
        assert "Invalid value for '--name': letters, digits, '-' and '_' only" in clean_typer_text(result.output)


class TestTasteSetDefaultCommand:
    @pytest.fixture(autouse=True)
    def mock_taste_set_default_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.taste_set_default_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(self, runner: CliRunner, mock_taste_set_default_logic: mock.AsyncMock) -> None:
        result = runner.invoke(app, ["taste", "set-default", "--email", "test@example.com", "--name", "my-profile"])
        assert result.exit_code == 0
        assert "Taste profile 'my-profile' is now the default of test@example.com." in result.output
        mock_taste_set_default_logic.assert_awaited_once_with(email="test@example.com", name="my-profile")

    def test__user_not_found(
        self,
        runner: CliRunner,
        mock_taste_set_default_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_taste_set_default_logic.side_effect = UserNotFoundError()
        result = runner.invoke(app, ["taste", "set-default", "--email", "test@example.com", "--name", "my-profile"])
        assert result.exit_code != 0
        assert "User not found with email: test@example.com" in clean_typer_text(result.output)

    def test__profile_not_found(
        self,
        runner: CliRunner,
        mock_taste_set_default_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_taste_set_default_logic.side_effect = TasteProfileNotFoundError()
        result = runner.invoke(app, ["taste", "set-default", "--email", "test@example.com", "--name", "my-profile"])
        assert result.exit_code != 0
        assert "Taste profile not found with name: my-profile" in clean_typer_text(result.output)

    def test__exception(
        self,
        runner: CliRunner,
        mock_taste_set_default_logic: mock.AsyncMock,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_taste_set_default_logic.side_effect = Exception("Boom")
        result = runner.invoke(app, ["taste", "set-default", "--email", "test@example.com", "--name", "my-profile"])
        assert result.exit_code == 1
        assert "Error: Boom" in clean_typer_text(result.stderr)


@pytest.mark.usefixtures("mock_wiring")
class TestTasteSetDefaultLogic:
    TARGET_PATH: Final[str] = TARGET_PATH

    async def test__user_not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await taste_set_default_logic(email="unknown@example.com", name="my-profile")
