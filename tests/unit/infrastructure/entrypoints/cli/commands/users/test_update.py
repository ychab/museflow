import uuid
from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.application.inputs.user import UserUpdateInput
from museflow.domain.enums import Locale
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.users.update import users_update_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner


class TestUsersUpdateParserCommand:
    @pytest.fixture(autouse=True)
    def mock_users_update_logic(self) -> Iterable[mock.AsyncMock]:
        target_path = "museflow.infrastructure.entrypoints.cli.commands.users.update.users_update_logic"
        with mock.patch(target_path, new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(self, runner: CliRunner, mock_users_update_logic: mock.AsyncMock) -> None:
        # fmt: off
        cmd_args = [
            "users", "update", f"{uuid.uuid4()}",
            "--email", "test@example.com",
            "--password", "testtest",
            "--locale", "fr",
        ]
        # fmt: on

        result = runner.invoke(app, cmd_args)
        assert result.exit_code == 0
        assert mock_users_update_logic.call_args.kwargs["user_in"] == UserUpdateInput(
            email="test@example.com", password="testtest", locale=Locale.FR
        )

    @pytest.mark.parametrize("user_id", ["123456", "foo-bar-baz"])
    def test__user_id__invalid(self, runner: CliRunner, user_id: str, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(
            app,
            ["users", "update", f"{user_id}", "--email", "test@example.com"],
        )
        assert result.exit_code != 0

        output = clean_typer_text(result.output)
        assert "Invalid value for 'user_id': Input should be a valid UUID" in output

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
            ["users", "update", f"{uuid.uuid4()}", "--email", email],
        )
        assert result.exit_code != 0

        output = clean_typer_text(result.output)
        assert f"Invalid value for '--email': value is not a valid email address: {expected_msg}" in output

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
            ["users", "update", f"{uuid.uuid4()}", "--password", password],
        )
        assert result.exit_code != 0
        assert f"Invalid value for '--password': {expected_msg}" in result.output


class TestUsersUpdateCommand:
    @pytest.fixture(autouse=True)
    def mock_users_update_logic(self) -> Iterable[mock.AsyncMock]:
        target_path = "museflow.infrastructure.entrypoints.cli.commands.users.update.users_update_logic"
        with mock.patch(target_path, new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(
        self,
        mock_users_update_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        user_id = uuid.uuid4()

        result = runner.invoke(app, ["users", "update", str(user_id), "--email", "new@example.com"])
        assert result.exit_code == 0

        output = clean_typer_text(result.stdout)
        assert f"User {user_id} updated successfully!" in output

    def test__no_attribute_to_update(
        self,
        mock_users_update_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["users", "update", str(uuid.uuid4())])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "1 validation error for UserUpdateInput" in output
        assert "At least one field must be provided for update" in output

    def test__user_not_found(
        self,
        mock_users_update_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_users_update_logic.side_effect = UserNotFoundError()
        user_id = uuid.uuid4()

        result = runner.invoke(app, ["users", "update", str(user_id), "--email", "new@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert f"User not found with ID {user_id}" in output

    def test__exceptions(
        self,
        mock_users_update_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_users_update_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["users", "update", str(uuid.uuid4()), "--email", "new@example.com"])
        assert result.exit_code != 0

        output = clean_typer_text(result.stderr)
        assert "Error: Boom" in output


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository")
class TestUsersUpdateLogic:
    TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.users.update"

    @pytest.fixture
    def mock_user_update(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{self.TARGET_PATH}.update_user", new_callable=mock.AsyncMock) as patched:
            yield patched

    async def test__user_not_found(
        self,
        mock_user_repository: mock.AsyncMock,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        mock_user_repository.get_by_id.return_value = None

        user_id = uuid.uuid4()
        with pytest.raises(UserNotFoundError):
            await users_update_logic(user_id, UserUpdateInput(email="new@example.com"))
