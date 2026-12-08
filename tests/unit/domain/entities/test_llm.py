import uuid
from decimal import Decimal

import pytest

from museflow.domain.entities.llm import LLMBudget
from museflow.domain.enums import LLMBudgetPeriod


class TestLLMBudget:
    def test__amount__negative(self) -> None:
        with pytest.raises(ValueError, match="An LLM budget cannot be negative: -1"):
            LLMBudget(user_id=uuid.uuid4(), period=LLMBudgetPeriod.WEEK, amount=Decimal(-1))
