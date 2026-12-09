from decimal import Decimal

from museflow.application.outputs.llm import LLMBudgetStatus
from museflow.infrastructure.entrypoints.api.v1.schemas.llm_budgets import LLMBudgetResponse


def to_llm_budget_response(status: LLMBudgetStatus) -> LLMBudgetResponse:
    # Capped at 1: the batch that crosses the budget is paid, so the spend may end over it, which a client would take
    # for a bug. A budget of 0 is used up from the start.
    used_share = min(status.spent / status.amount, Decimal(1)) if status.amount else Decimal(1)
    return LLMBudgetResponse(period=status.period, used_share=float(used_share), resets_at=status.resets_at)
