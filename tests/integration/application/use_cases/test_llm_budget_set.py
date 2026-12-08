from decimal import Decimal

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.llm_budget_set import set_llm_budget
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod


class TestSetLLMBudget:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort) -> None:
        budget = await set_llm_budget(user_id=user.id, period=LLMBudgetPeriod.DAY, amount=Decimal("0.5"), uow=uow)

        assert budget.period == LLMBudgetPeriod.DAY
        assert budget.amount == Decimal("0.5")
        async with uow:
            assert await uow.llm_budgets.get_list(user.id) == [budget]
