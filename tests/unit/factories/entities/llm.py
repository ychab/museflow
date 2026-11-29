from decimal import Decimal

from polyfactory import Use
from polyfactory.factories import DataclassFactory

from museflow.domain.entities.llm import LLMBudget
from museflow.domain.entities.llm import LLMUsageRecord

from tests.unit.factories.value_objects.llm import LLMUsageFactory


class LLMUsageRecordFactory(DataclassFactory[LLMUsageRecord]):
    __model__ = LLMUsageRecord
    __use_defaults__ = True

    usage = Use(LLMUsageFactory.build)


class LLMBudgetFactory(DataclassFactory[LLMBudget]):
    __model__ = LLMBudget
    __use_defaults__ = True

    # A generated Decimal may be negative, which the entity refuses.
    amount = Use(DataclassFactory.__random__.choice, [Decimal("0.5"), Decimal(1), Decimal(2), Decimal(5)])
