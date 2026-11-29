from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.llm_budget_delete import delete_llm_budget
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod

from tests.integration.factories.models.llm import LLMBudgetModelFactory


class TestDeleteLLMBudget:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort) -> None:
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK)

        deleted = await delete_llm_budget(user_id=user.id, period=LLMBudgetPeriod.WEEK, uow=uow)

        assert deleted is True
        async with uow:
            assert await uow.llm_budgets.get_list(user.id) == []
