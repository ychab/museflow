from datetime import UTC
from datetime import datetime
from datetime import timedelta
from decimal import Decimal

from museflow.application.outputs.llm import LLMBudgetStatus
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.llm_budget_list import get_llm_budgets
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.utils.dates import get_period_bounds

from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.llm import LLMUsageModelFactory


class TestGetLLMBudgets:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort) -> None:
        week_start, week_end = get_period_bounds(LLMBudgetPeriod.WEEK, datetime.now(UTC))
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal(5))
        await LLMUsageModelFactory.create_async(user_id=user.id, cost=Decimal("0.75"))
        # Spent last week: not counted.
        await LLMUsageModelFactory.create_async(
            user_id=user.id,
            created_at=week_start - timedelta(seconds=1),
            cost=Decimal(3),
        )

        statuses = await get_llm_budgets(
            user_id=user.id,
            default_budgets={LLMBudgetPeriod.WEEK: Decimal(2)},
            uow=uow,
        )

        assert statuses == [
            LLMBudgetStatus(
                period=LLMBudgetPeriod.WEEK,
                amount=Decimal(5),
                is_default=False,
                spent=Decimal("0.75"),
                resets_at=week_end,
            )
        ]

    async def test__default(self, user: User, uow: UnitOfWorkPort) -> None:
        _, day_end = get_period_bounds(LLMBudgetPeriod.DAY, datetime.now(UTC))

        statuses = await get_llm_budgets(
            user_id=user.id,
            default_budgets={LLMBudgetPeriod.DAY: Decimal("0.5")},
            uow=uow,
        )

        assert statuses == [
            LLMBudgetStatus(
                period=LLMBudgetPeriod.DAY,
                amount=Decimal("0.5"),
                is_default=True,
                spent=Decimal(0),
                resets_at=day_end,
            )
        ]
