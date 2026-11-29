import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Final
from unittest import mock

import pytest
from typer.testing import CliRunner

from museflow.domain.entities.llm import LLMBudget
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.exceptions import UserNotFoundError
from museflow.infrastructure.entrypoints.cli.commands.llm.budget.set_ import llm_budget_set_logic
from museflow.infrastructure.entrypoints.cli.main import app

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner

TARGET_PATH: Final[str] = "museflow.infrastructure.entrypoints.cli.commands.llm.budget.set_"


class TestLlmBudgetSetParserCommand:
    @pytest.fixture(autouse=True)
    def mock_llm_budget_set_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.llm_budget_set_logic", new_callable=mock.AsyncMock) as patched:
            patched.return_value = LLMBudget(user_id=uuid.uuid4(), period=LLMBudgetPeriod.WEEK, amount=Decimal(2))
            yield patched

    def test__nominal(self, mock_llm_budget_set_logic: mock.AsyncMock, runner: CliRunner) -> None:
        cmd_args = ["llm", "budget", "set", "--email", "test@example.com", "--period", "week", "--amount", "2.50"]

        result = runner.invoke(app, cmd_args)

        assert result.exit_code == 0
        mock_llm_budget_set_logic.assert_called_once_with(
            email="test@example.com", period=LLMBudgetPeriod.WEEK, amount=Decimal("2.50")
        )

    @pytest.mark.parametrize(
        ("amount", "expected_msg"),
        [
            pytest.param("two", "Amount must be a number, got 'two'", id="not_a_number"),
            pytest.param("-1", "Amount must be 0 or more, got '-1'", id="negative"),
            pytest.param("NaN", "Amount must be 0 or more, got 'NaN'", id="not_finite"),
        ],
    )
    def test__amount__invalid(
        self,
        runner: CliRunner,
        amount: str,
        expected_msg: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        cmd_args = ["llm", "budget", "set", "--email", "test@example.com", "--period", "week", "--amount", amount]

        result = runner.invoke(app, cmd_args)

        assert result.exit_code != 0
        assert f"Invalid value for '--amount': {expected_msg}" in clean_typer_text(result.output)

    def test__period__invalid(self, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        cmd_args = ["llm", "budget", "set", "--email", "test@example.com", "--period", "month", "--amount", "2"]

        result = runner.invoke(app, cmd_args)

        assert result.exit_code != 0
        assert "Invalid value for '--period': Value error, 'month' is not one of 'day', 'week'" in clean_typer_text(
            result.output
        )


class TestLlmBudgetSetCommand:
    @pytest.fixture(autouse=True)
    def mock_llm_budget_set_logic(self) -> Iterable[mock.AsyncMock]:
        with mock.patch(f"{TARGET_PATH}.llm_budget_set_logic", new_callable=mock.AsyncMock) as patched:
            yield patched

    def test__nominal(
        self,
        mock_llm_budget_set_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_set_logic.return_value = LLMBudget(
            user_id=uuid.uuid4(), period=LLMBudgetPeriod.DAY, amount=Decimal("0.5")
        )

        result = runner.invoke(
            app, ["llm", "budget", "set", "--email", "test@example.com", "--period", "day", "--amount", "0.5"]
        )

        assert result.exit_code == 0
        assert "LLM budget of test@example.com per day: $0.50." in clean_typer_text(result.output)

    def test__user_not_found(
        self,
        mock_llm_budget_set_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_set_logic.side_effect = UserNotFoundError()

        result = runner.invoke(
            app, ["llm", "budget", "set", "--email", "test@example.com", "--period", "day", "--amount", "0.5"]
        )

        assert result.exit_code != 0
        assert "User not found with email: test@example.com" in clean_typer_text(result.stderr)

    def test__generic_exception(
        self,
        mock_llm_budget_set_logic: mock.AsyncMock,
        runner: CliRunner,
        clean_typer_text: TextCleaner,
    ) -> None:
        mock_llm_budget_set_logic.side_effect = Exception("Boom")

        result = runner.invoke(
            app, ["llm", "budget", "set", "--email", "test@example.com", "--period", "day", "--amount", "0.5"]
        )

        assert result.exit_code == 1
        assert "Error: Boom" in clean_typer_text(result.stderr)


@pytest.mark.usefixtures("mock_wiring", "mock_user_repository")
class TestLlmBudgetSetLogic:
    TARGET_PATH: Final[str] = TARGET_PATH

    async def test__user__not_found(self, mock_user_repository: mock.AsyncMock) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserNotFoundError):
            await llm_budget_set_logic(email="test@example.com", period=LLMBudgetPeriod.WEEK, amount=Decimal(2))
