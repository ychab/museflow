import logging
from datetime import UTC
from datetime import datetime
from decimal import Decimal
from unittest import mock

import pytest

from museflow.application.services.llm_budget import LLMBudgetService
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.exceptions import LLMBudgetExceededError

from tests.unit.factories.entities.llm import LLMBudgetFactory


class TestLLMBudgetServiceCheck:
    async def test__all_periods_exceeded__retry_at_latest(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_llm_budget_repository: mock.AsyncMock,
        mock_llm_usage_repository: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_llm_budget_repository.get_list.return_value = [
            LLMBudgetFactory.build(user_id=user.id, period=LLMBudgetPeriod.DAY, amount=Decimal("0.5"))
        ]
        # The spend of the day, then of the week: both reach their budget.
        mock_llm_usage_repository.sum_cost.side_effect = [Decimal("0.5"), Decimal("2.1")]

        with caplog.at_level(logging.WARNING), pytest.raises(LLMBudgetExceededError) as exc_info:
            await LLMBudgetService(mock_uow).check(
                user.id,
                {LLMBudgetPeriod.WEEK: Decimal(2)},
                now=datetime(2026, 12, 3, 15, 42, tzinfo=UTC),
            )

        assert exc_info.value.retry_at == datetime(2026, 12, 7, tzinfo=UTC)
        assert "0.5" not in str(exc_info.value)
        assert [record.getMessage() for record in caplog.records] == [
            f"LLM budget exceeded: user {user.id}, day spend 0.5 of 0.5 USD",
            f"LLM budget exceeded: user {user.id}, week spend 2.1 of 2 USD",
        ]
        assert caplog.records[1].__dict__["period"] == "week"
        assert caplog.records[1].__dict__["spent"] == "2.1"
        assert caplog.records[1].__dict__["amount"] == "2"

    async def test__one_period_exceeded__retry_at_its_end(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_llm_budget_repository: mock.AsyncMock,
        mock_llm_usage_repository: mock.AsyncMock,
    ) -> None:
        mock_llm_budget_repository.get_list.return_value = []
        mock_llm_usage_repository.sum_cost.side_effect = [Decimal("0.6"), Decimal("1.2")]

        with pytest.raises(LLMBudgetExceededError) as exc_info:
            await LLMBudgetService(mock_uow).check(
                user.id,
                {LLMBudgetPeriod.DAY: Decimal("0.5"), LLMBudgetPeriod.WEEK: Decimal(2)},
                now=datetime(2026, 12, 3, 15, 42, tzinfo=UTC),
            )

        assert exc_info.value.retry_at == datetime(2026, 12, 4, tzinfo=UTC)
