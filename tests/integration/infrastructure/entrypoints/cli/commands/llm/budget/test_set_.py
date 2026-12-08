from decimal import Decimal

from museflow.application.ports.repositories.llm import LLMBudgetRepository
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.infrastructure.entrypoints.cli.commands.llm.budget.set_ import llm_budget_set_logic


class TestLlmBudgetSetLogic:
    async def test__nominal(self, user: User, llm_budget_repository: LLMBudgetRepository) -> None:
        budget = await llm_budget_set_logic(email=user.email, period=LLMBudgetPeriod.WEEK, amount=Decimal(3))

        assert await llm_budget_repository.get_list(user.id) == [budget]
