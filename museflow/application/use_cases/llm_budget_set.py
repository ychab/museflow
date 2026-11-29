import uuid
from decimal import Decimal

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.llm import LLMBudget
from museflow.domain.enums import LLMBudgetPeriod


async def set_llm_budget(
    user_id: uuid.UUID,
    period: LLMBudgetPeriod,
    amount: Decimal,
    uow: UnitOfWorkPort,
) -> LLMBudget:
    """Gives the user a budget of their own for the period, in place of the default.

    Raises:
        ValueError: If the amount is negative.
    """
    budget = LLMBudget(user_id=user_id, period=period, amount=amount)

    async with uow:
        return await uow.llm_budgets.upsert(budget)
