import uuid
from datetime import UTC
from datetime import datetime

from museflow.application.outputs.llm import LLMBudgetStatus
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.llm_budget import LLMBudgetService
from museflow.domain.types import LLMBudgetAmounts


async def get_llm_budgets(
    user_id: uuid.UUID | None,
    default_budgets: LLMBudgetAmounts,
    uow: UnitOfWorkPort,
) -> list[LLMBudgetStatus]:
    """Where the user, or the service when None, stands against each budget of the current periods."""
    async with uow:
        return await LLMBudgetService(uow).get_statuses(user_id, default_budgets, now=datetime.now(UTC))
