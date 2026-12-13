from collections.abc import Iterable
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.domain.enums import Locale
from museflow.domain.exceptions import UserAlreadyExistsError
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner


class TestUsersCreateParserCommand:
    @pytest.fixture(autouse=True)
    def mock_create_user_logic(self) -> Iterable[mock.AsyncMock]:
        target_path = "museflow.infrastructure.entrypoints.cli.commands.users.create.users_create_logic"
        with mock.patch(target_path, new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(self, runner: CliRunner, mock_create_user_logic: mock.AsyncMock) -> None:
        result = runner.invoke(
            app,
            ["users", "create", "--email", "test@example.com", "--password", "testtest", "--locale", "fr"],
        )
        assert result.exit_code == 0
        mock_create_user_logic.assert_called_once_with("test@example.com", "testtest", Locale.FR)

    @pytest.fixture
    def cli_email(self) -> Iterable[str]:
        with mock.patch.object(app_settings, "CLI_DEFAULT_EMAIL", "setting@example.com") as patched:
            yield patched

    @pytest.mark.usefixtures("cli_email")
    def test__email__missing__setting_ignored(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["users", "create", "--password", "testtest"])
        assert result.exit_code != 0
        assert "Missing option '--email'" in clean_typer_text(result.output)

    def test__password__prompted_when_omitted(self, runner: CliRunner, mock_create_user_logic: mock.AsyncMock) -> None:
        result = runner.invoke(
            app,
            ["users", "create", "--email", "test@example.com"],
            input="testtest\ntesttest\n",
        )
        assert result.exit_code == 0
        assert mock_create_user_logic.await_args_list[0].args[1] == "testtest"

    def test__help__password_not_required(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["users", "create", "--help"])
        assert result.exit_code == 0
        output = clean_typer_text(result.output)
        password_section = output.split("--password", 1)[1]
        assert "prompted if omitted" in password_section
        assert "[required]" not in password_section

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
        result = runner.invoke(
            app,
            ["users", "create", "--email", email, "--password", "testtest"],
        )
        assert result.exit_code != 0

        output = clean_typer_text(result.output)
        assert f"Invalid value for '--email': value is not a valid email address: {expected_msg}" in output

    @pytest.mark.parametrize(
        "password",
        [
            pytest.param("test", id="too_short"),
            pytest.param("".join("test" for _ in range(30)), id="too_long"),
        ],
    )
    def test__password__invalid__prompt(self, password: str, runner: CliRunner) -> None:
        result = runner.invoke(
            app,
            ["users", "create", "--email", "cli_test@example.com"],
            input=f"{password}\n{password}\n",
        )
        assert result.exit_code != 0
        assert "Error: The value you entered was invalid." in result.stdout

    @pytest.mark.parametrize(
        ("password", "expected_msg"),
        [
            pytest.param(
                "test",
                "String should have at least 8 characters",
                id="too_short",
            ),
            pytest.param(
                "".join("test" for _ in range(30)),
                "String should have at most 100 characters",
                id="too_long",
            ),
        ],
    )
    def test__password__invalid__flag(self, runner: CliRunner, password: str, expected_msg: str) -> None:
        result = runner.invoke(
            app,
            ["users", "create", "--email", "cli_test@example.com", "--password", password],
        )
        assert result.exit_code != 0
        assert f"Invalid value for '--password': {expected_msg}" in result.output


class TestUsersCreateCommand:
    @pytest.fixture
    def mock_users_create_logic(self) -> Iterable[mock.AsyncMock]:
        target_path = "museflow.infrastructure.entrypoints.cli.commands.users.create.users_create_logic"
        with mock.patch(target_path, new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(
        self,
        mock_users_create_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["users", "create", "--email", "test@example.com", "--password", "testtest"])
        assert result.exit_code == 0

        output = clean_typer_text(result.stdout)
        assert "User test@example.com created successfully!" in output

    def test__user_already_exists(
        self,
        mock_users_create_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_users_create_logic.side_effect = UserAlreadyExistsError()

        result = runner.invoke(app, ["users", "create", "--email", "test@example.com", "--password", "testtest"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "User with email test@example.com already exists." in output

    def test__unexpected_exceptions(
        self,
        mock_users_create_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_users_create_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["users", "create", "--email", "test@example.com", "--password", "testtest"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output
