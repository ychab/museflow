from decimal import Decimal
from enum import StrEnum
from typing import Final

from opentelemetry import metrics
from opentelemetry.metrics import Counter
from opentelemetry.metrics import Histogram
from opentelemetry.metrics import Meter
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE


class SelfHealOutcome(StrEnum):
    # None for a call lost for another reason, even while it was healing (a truncated reply, an outage): an LLM error
    FIRST_TRY = "first_try"  # nothing to heal: the calls the two others are a share of
    HEALED = "healed"  # the model corrected its reply
    EXHAUSTED = "exhausted"  # still invalid after the last try: the call is lost


class LLMMetrics:
    _meter: Final[Meter] = metrics.get_meter("museflow")

    _STEP: Final[str] = "museflow.llm.step"
    _SELF_HEAL_OUTCOME: Final[str] = "museflow.llm.self_heal.outcome"
    # The names of the GenAI conventions, written out: they left the semconv package, which deprecates its constants
    _MODEL: Final[str] = "gen_ai.response.model"
    _OPERATION: Final[str] = "gen_ai.operation.name"
    _PROVIDER: Final[str] = "gen_ai.provider.name"
    _TOKEN_TYPE: Final[str] = "gen_ai.token.type"

    _cost: Final[Counter] = _meter.create_counter(
        "museflow.llm.cost",
        unit="{USD}",
        description="Cost of the LLM replies, unusable ones included",
    )
    _tokens: Final[Histogram] = _meter.create_histogram(
        "gen_ai.client.token.usage",
        unit="{token}",
        description="Tokens of each LLM call, reasoning counted in the output",
        # A third of the conventions' bounds: from a short reply to the longest prompt, the tracks of a period
        explicit_bucket_boundaries_advisory=(256, 1024, 4096, 16384, 65536),
    )
    _errors: Final[Counter] = _meter.create_counter(
        "museflow.llm.errors",
        unit="{error}",
        description="LLM calls lost, past their retries and self-healing",
    )
    _self_heal: Final[Counter] = _meter.create_counter(
        "museflow.llm.self_heal",
        unit="{call}",
        description="LLM calls by the tries they took to give a valid reply",
    )

    @classmethod
    def record_usage(cls, step: str, model: str, input_tokens: int, output_tokens: int, cost: Decimal) -> None:
        """Call it for every reply billed.

        Args:
            model: The one that replied, which a fallback makes differ from the one asked.
            output_tokens: Reasoning included.
        """
        cls._cost.add(float(cost), {cls._STEP: step, cls._MODEL: model})

        attributes = {cls._OPERATION: "chat", cls._PROVIDER: "openrouter", cls._MODEL: model}
        cls._tokens.record(input_tokens, {**attributes, cls._TOKEN_TYPE: "input"})
        cls._tokens.record(output_tokens, {**attributes, cls._TOKEN_TYPE: "output"})

    @classmethod
    def record_error(cls, error_type: str) -> None:
        cls._errors.add(1, {ERROR_TYPE: error_type})

    @classmethod
    def record_self_heal(cls, step: str, outcome: SelfHealOutcome) -> None:
        cls._self_heal.add(1, {cls._STEP: step, cls._SELF_HEAL_OUTCOME: outcome})
