from collections.abc import Iterable
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.llm.budget.reset import llm_budget_reset_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.llm.budget.reset"


class TestLlmBudgetResetParserCommand:
    @pytest.fixture(autouse=True)
    def mock_llm_budget_reset_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.llm_budget_reset_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__period__missing(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["llm", "budget", "reset", "--email", "test@example.com"])

        assert result.exit_code != 0
        assert "Missing option '--period'" in clean_typer_text(result.output)


class TestLlmBudgetResetCommand:
    @pytest.fixture(autouse=True)
    def mock_llm_budget_reset_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.llm_budget_reset_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(
        self,
        mock_llm_budget_reset_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_reset_logic.return_value = True

        result = runner.invoke(app, ["llm", "budget", "reset", "--email", "test@example.com", "--period", "week"])

        assert result.exit_code == 0
        assert "LLM budget of test@example.com per week: back to the default." in clean_typer_text(result.output)

    def test__already_default(
        self,
        mock_llm_budget_reset_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_reset_logic.return_value = False

        result = runner.invoke(app, ["llm", "budget", "reset", "--email", "test@example.com", "--period", "week"])

        assert result.exit_code == 0
        assert "LLM budget of test@example.com per week: already the default." in clean_typer_text(result.output)

    def test__user_not_found(
        self,
        mock_llm_budget_reset_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_reset_logic.side_effect = UserNotFoundError()

        result = runner.invoke(app, ["llm", "budget", "reset", "--email", "test@example.com", "--period", "week"])

        assert result.exit_code != 0
        assert "User not found with email: test@example.com" in clean_typer_text(result.stderr)

    def test__generic_exception(
        self,
        mock_llm_budget_reset_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_reset_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["llm", "budget", "reset", "--email", "test@example.com", "--period", "week"])

        assert result.exit_code == 1
        assert "Error: Boom" in clean_typer_text(result.stderr)


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository")
class TestLlmBudgetResetLogic:
    TARGET_PATH: Final[str] = TARGET_PATH

    async def test__user__not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await llm_budget_reset_logic(email="test@example.com", period=LLMBudgetPeriod.WEEK)
