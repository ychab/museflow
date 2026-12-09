from fastapi import APIRouter

from museflow.application.use_cases.llm_budget_list import get_llm_budgets
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import DefaultLLMBudgetsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.v1.mappers.llm_budgets import to_llm_budget_response
from museflow.infrastructure.entrypoints.api.v1.schemas.llm_budgets import LLMBudgetsResponse

router = APIRouter()


@router.get("", name="llm_budget_list")
async def list_llm_budgets(
    current_user: CurrentUserDep,
    default_budgets: DefaultLLMBudgetsDep,
    uow: UnitOfWorkDep,
) -> LLMBudgetsResponse:
    """How much of the user's LLM budget each capped period has used, and when it resets: no amount."""
    statuses = await get_llm_budgets(user_id=current_user.id, default_budgets=default_budgets, uow=uow)
    return LLMBudgetsResponse(items=[to_llm_budget_response(status) for status in statuses])
