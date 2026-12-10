from collections.abc import Iterable
from datetime import UTC
from datetime import datetime
from decimal import Decimal
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.application.outputs.llm import LLMBudgetStatus
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.llm.budget.view import llm_budget_view_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.llm.budget.view"


class TestLlmBudgetViewParserCommand:
    @pytest.fixture(autouse=True)
    def mock_llm_budget_view_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.llm_budget_view_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = []
            yield patched

    def test__email__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["llm", "budget", "view", "--email", "testtest.com"])

        assert result.exit_code != 0
        assert "Invalid value for '--email'" in clean_typer_text(result.output)


class TestLlmBudgetViewCommand:
    @pytest.fixture(autouse=True)
    def mock_llm_budget_view_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.llm_budget_view_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(
        self,
        mock_llm_budget_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_view_logic.return_value = [
            LLMBudgetStatus(
                period=LLMBudgetPeriod.DAY,
                amount=Decimal("0.5"),
                is_default=False,
                spent=Decimal("0.6"),
                resets_at=datetime(2026, 12, 4, tzinfo=UTC),
            ),
            LLMBudgetStatus(
                period=LLMBudgetPeriod.WEEK,
                amount=Decimal(2),
                is_default=True,
                spent=Decimal("1.25"),
                resets_at=datetime(2026, 12, 7, tzinfo=UTC),
            ),
        ]

        result = runner.invoke(app, ["llm", "budget", "view", "--email", "test@example.com"])

        assert result.exit_code == 0
        output = clean_typer_text(result.output)
        assert "day $0.50 $0.6000 2026-12-04 00:00" in output
        assert "week $2.00 (default) $1.2500 2026-12-07 00:00" in output

    def test__service(
        self,
        mock_llm_budget_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_view_logic.return_value = [
            LLMBudgetStatus(
                period=LLMBudgetPeriod.WEEK,
                amount=Decimal(2),
                is_default=True,
                spent=Decimal("0.3"),
                resets_at=datetime(2026, 12, 7, tzinfo=UTC),
            ),
        ]

        result = runner.invoke(app, ["llm", "budget", "view", "--service"])

        assert result.exit_code == 0
        mock_llm_budget_view_logic.assert_awaited_once_with(email=None)
        output = clean_typer_text(result.output)
        assert "LLM budgets of the service" in output
        assert "week $2.00 $0.3000 2026-12-07 00:00" in output

    def test__no_budget(
        self,
        mock_llm_budget_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_view_logic.return_value = []

        result = runner.invoke(app, ["llm", "budget", "view", "--email", "test@example.com"])

        assert result.exit_code == 0
        assert "No LLM budget caps the spend of test@example.com." in clean_typer_text(result.output)

    def test__user_not_found(
        self,
        mock_llm_budget_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_view_logic.side_effect = UserNotFoundError()

        result = runner.invoke(app, ["llm", "budget", "view", "--email", "test@example.com"])

        assert result.exit_code != 0
        assert "User not found with email: test@example.com" in clean_typer_text(result.stderr)

    def test__generic_exception(
        self,
        mock_llm_budget_view_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_view_logic.side_effect = Exception("Boom")

        result = runner.invoke(app, ["llm", "budget", "view", "--email", "test@example.com"])

        assert result.exit_code == 1
        assert "Error: Boom" in clean_typer_text(result.stderr)


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository")
class TestLlmBudgetViewLogic:
    TARGET_PATH: Final[str] = TARGET_PATH

    async def test__user__not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await llm_budget_view_logic(email="test@example.com")
