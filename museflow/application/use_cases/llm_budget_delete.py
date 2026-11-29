import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.enums import LLMBudgetPeriod


async def delete_llm_budget(user_id: uuid.UUID, period: LLMBudgetPeriod, uow: UnitOfWorkPort) -> bool:
    """Deletes the user's own budget for the period, which takes the default again. Returns whether one existed."""
    async with uow:
        return await uow.llm_budgets.delete(user_id, period)
