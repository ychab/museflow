from decimal import Decimal

from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.infrastructure.entrypoints.cli.commands.llm.budget.view import llm_budget_view_logic

from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.llm import LLMUsageModelFactory


class TestLlmBudgetViewLogic:
    async def test__nominal(self, user: User) -> None:
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.DAY, amount=Decimal(1))
        await LLMUsageModelFactory.create_async(user_id=user.id, cost=Decimal("0.25"))

        statuses = await llm_budget_view_logic(email=user.email)

        # The default of the settings for the week: $2.
        assert [(status.period, status.amount, status.is_default, status.spent) for status in statuses] == [
            (LLMBudgetPeriod.DAY, Decimal(1), False, Decimal("0.25")),
            (LLMBudgetPeriod.WEEK, Decimal(2), True, Decimal("0.25")),
        ]
