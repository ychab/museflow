from museflow.application.ports.repositories.llm import LLMBudgetRepository
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.infrastructure.entrypoints.cli.commands.llm.budget.reset import llm_budget_reset_logic

from tests.integration.factories.models.llm import LLMBudgetModelFactory


class TestLlmBudgetResetLogic:
    async def test__nominal(self, user: User, llm_budget_repository: LLMBudgetRepository) -> None:
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.DAY)

        deleted = await llm_budget_reset_logic(email=user.email, period=LLMBudgetPeriod.DAY)

        assert deleted is True
        assert await llm_budget_repository.get_list(user.id) == []
