from polyfactory.factories.pydantic_factory import ModelFactory

from museflow.application.inputs.llm import LLMUsageEntryInput


class LLMUsageEntryInputFactory(ModelFactory[LLMUsageEntryInput]):
    __model__ = LLMUsageEntryInput
