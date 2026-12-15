"""Our own metrics, every instrument in one place: what each one tells is in `docs/technical/observability.md`.

No-ops until `configure_telemetry` sets the meter provider of the process, and for good when telemetry is off.
"""

from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final

from opentelemetry import metrics
from opentelemetry.metrics import Counter
from opentelemetry.metrics import Histogram
from opentelemetry.metrics import Meter
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE

from museflow.domain.entities.job import Job
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import MusicProvider

_JOB_KIND: Final[str] = "museflow.job.kind"
_JOB_STATUS: Final[str] = "museflow.job.status"
_LLM_STEP: Final[str] = "museflow.llm.step"
_PROVIDER_NAME: Final[str] = "museflow.provider.name"
_RATE_LIMIT_SOURCE: Final[str] = "museflow.rate_limit.source"

# The names of the GenAI conventions, written out: they left the semconv package, which deprecates its constants
_GEN_AI_MODEL: Final[str] = "gen_ai.response.model"
_GEN_AI_OPERATION: Final[str] = "gen_ai.operation.name"
_GEN_AI_PROVIDER: Final[str] = "gen_ai.provider.name"
_GEN_AI_TOKEN_TYPE: Final[str] = "gen_ai.token.type"

_meter: Final[Meter] = metrics.get_meter("museflow")

# --- Jobs ---

_job_ended: Final[Counter] = _meter.create_counter(
    "museflow.job.ended",
    unit="{job}",
    description="Jobs ended, done or failed",
)
_job_duration: Final[Histogram] = _meter.create_histogram(
    "museflow.job.duration",
    unit="s",
    description="From the first start of a job to its end",
    # From a playlist of the history, in seconds, to the many LLM calls of a taste build
    explicit_bucket_boundaries_advisory=(1, 5, 15, 30, 60, 120, 300, 600, 1200, 1800),
)
_job_wait: Final[Histogram] = _meter.create_histogram(
    "museflow.job.wait",
    unit="s",
    description="From the request of a job to its first start",
    # From a job relayed at once to one behind others in its queue
    explicit_bucket_boundaries_advisory=(0.1, 0.5, 1, 5, 15, 60, 300),
)

# --- LLM ---

_llm_cost: Final[Counter] = _meter.create_counter(
    "museflow.llm.cost",
    unit="{USD}",
    description="Cost of the LLM replies, unusable ones included",
)
_llm_tokens: Final[Histogram] = _meter.create_histogram(
    "gen_ai.client.token.usage",
    unit="{token}",
    description="Tokens of each LLM call, reasoning counted in the output",
    # A third of the conventions' bounds: from a short reply to the longest prompt, the tracks of a period
    explicit_bucket_boundaries_advisory=(256, 1024, 4096, 16384, 65536),
)
_llm_errors: Final[Counter] = _meter.create_counter(
    "museflow.llm.errors",
    unit="{error}",
    description="LLM calls lost, past their retries and self-healing",
)

# --- Providers ---

_provider_rate_limited: Final[Counter] = _meter.create_counter(
    "museflow.provider.rate_limited",
    unit="{refusal}",
    description="Provider calls refused by a rate limit, the provider's or the one our processes share",
)
_provider_rate_limit_wait: Final[Histogram] = _meter.create_histogram(
    "museflow.provider.rate_limit_wait",
    unit="s",
    description="Wait of each provider call for its slot of the shared rate limit",
    # The first bucket holds the calls that don't wait
    explicit_bucket_boundaries_advisory=(0, 1, 5, 15, 30),
)


class RateLimitSource(StrEnum):
    HTTP_429 = "http_429"  # each 429 received, the retried ones included
    SHARED_LIMIT = "shared_limit"  # our own limit, when its next slot is too far to wait


# The dates below are never None: the statements that start and end a job set them. No guard, which could only fail a
# job for the sake of its metric.


def record_job_started(job: Job) -> None:
    """Call it on the first start only: a resumed job has waited once."""
    wait = job.started_at - job.created_at  # type: ignore[operator]
    _job_wait.record(wait.total_seconds(), {_JOB_KIND: job.kind})


def record_job_ended(job: Job) -> None:
    attributes = {_JOB_KIND: job.kind, _JOB_STATUS: job.status}

    _job_ended.add(1, {**attributes, ERROR_TYPE: job.error.code} if job.error else attributes)

    # A stalled job ends when the sweep finds it, long after its work stopped: no duration of the work
    if job.error and job.error.code == JobErrorCode.STALLED:
        return
    duration = job.finished_at - job.started_at  # type: ignore[operator]
    _job_duration.record(duration.total_seconds(), attributes)


def record_llm_usage(step: str, model: str, input_tokens: int, output_tokens: int, cost: Decimal) -> None:
    """Call it for every reply billed.

    Args:
        model: The one that replied, which a fallback makes differ from the one asked.
        output_tokens: Reasoning included.
    """
    _llm_cost.add(float(cost), {_LLM_STEP: step, _GEN_AI_MODEL: model})

    attributes = {_GEN_AI_OPERATION: "chat", _GEN_AI_PROVIDER: "openrouter", _GEN_AI_MODEL: model}
    _llm_tokens.record(input_tokens, {**attributes, _GEN_AI_TOKEN_TYPE: "input"})
    _llm_tokens.record(output_tokens, {**attributes, _GEN_AI_TOKEN_TYPE: "output"})


def record_llm_error(error_type: str) -> None:
    _llm_errors.add(1, {ERROR_TYPE: error_type})


def record_provider_rate_limited(provider: MusicProvider, source: RateLimitSource) -> None:
    _provider_rate_limited.add(1, {_PROVIDER_NAME: provider, _RATE_LIMIT_SOURCE: source})


def record_provider_rate_limit_wait(provider: MusicProvider, wait: timedelta) -> None:
    _provider_rate_limit_wait.record(wait.total_seconds(), {_PROVIDER_NAME: provider})
