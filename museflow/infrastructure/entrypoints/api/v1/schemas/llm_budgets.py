from datetime import datetime

from pydantic import BaseModel
from pydantic import Field

from museflow.domain.enums import LLMBudgetPeriod


class LLMBudgetResponse(BaseModel):
    period: LLMBudgetPeriod = Field(description="The calendar period the budget caps, in UTC")
    used_share: float = Field(
        ge=0, le=1, description="The share of the period's budget spent, from 0 to 1: at 1, paid jobs are refused"
    )
    resets_at: datetime = Field(description="When the next period starts, the spend back to 0")


class LLMBudgetsResponse(BaseModel):
    items: list[LLMBudgetResponse] = Field(description="One budget per capped period; empty when none is capped")
