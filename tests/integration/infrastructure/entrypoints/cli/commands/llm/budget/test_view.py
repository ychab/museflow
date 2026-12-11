from collections.abc import Iterable
from decimal import Decimal
from unittest import mock

import pytest

from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.types import LLMBudgetAmounts
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.cli.commands.llm.budget.view import llm_budget_view_logic

from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.llm import LLMUsageModelFactory


class TestLlmBudgetViewLogic:
    @pytest.fixture
    def llm_service_budgets(self) -> Iterable[LLMBudgetAmounts]:
        # Not the users' default, so that the test tells which setting was read
        budgets = {LLMBudgetPeriod.WEEK: Decimal(3)}
        with mock.patch.object(app_settings, "LLM_SERVICE_BUDGETS", budgets):
            yield budgets

    async def test__nominal(self, user: User) -> None:
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.DAY, amount=Decimal(1))
        await LLMUsageModelFactory.create_async(user_id=user.id, cost=Decimal("0.25"))

        statuses = await llm_budget_view_logic(email=user.email)

        # The default of the settings for the week: $2.
        assert [(status.period, status.amount, status.is_default, status.spent) for status in statuses] == [
            (LLMBudgetPeriod.DAY, Decimal(1), False, Decimal("0.25")),
            (LLMBudgetPeriod.WEEK, Decimal(2), True, Decimal("0.25")),
        ]

    async def test__service(self, user: User, llm_service_budgets: LLMBudgetAmounts) -> None:
        await LLMUsageModelFactory.create_async(user_id=None, cost=Decimal("0.25"))
        await LLMUsageModelFactory.create_async(user_id=user.id, cost=Decimal(1))

        statuses = await llm_budget_view_logic(email=None)

        assert [(status.period, status.amount, status.spent) for status in statuses] == [
            (LLMBudgetPeriod.WEEK, llm_service_budgets[LLMBudgetPeriod.WEEK], Decimal("0.25"))
        ]
