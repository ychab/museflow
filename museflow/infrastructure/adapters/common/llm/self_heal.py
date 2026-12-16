import functools
import logging
from collections.abc import Awaitable
from collections.abc import Callable
from typing import Concatenate

from museflow.infrastructure.adapters.common.llm.exceptions import LLMResponseError
from museflow.infrastructure.adapters.common.llm.schemas import ChatMessage
from museflow.infrastructure.observability.telemetry.metrics.llm import LLMMetrics
from museflow.infrastructure.observability.telemetry.metrics.llm import SelfHealOutcome
from museflow.infrastructure.settings.openrouter import openrouter_settings

logger = logging.getLogger(__name__)


def self_heal[T, S, **P](
    *,
    max_retries: int = openrouter_settings.VALIDATION_MAX_RETRIES,
) -> Callable[
    [Callable[Concatenate[S, list[ChatMessage], P], Awaitable[T]]],
    Callable[Concatenate[S, list[ChatMessage], P], Awaitable[T]],
]:
    """Self-healing for LLM structured outputs, in the spirit of tenacity's `@retry`.

    Meant to wrap a method that parses its reply with `parse_completion`. When the model answers with invalid JSON or
    a payload that violates the response model, the method is called again with the conversation extended by the bad
    answer and the validation error, so that the model can correct itself (up to `max_retries` extra attempts). Other
    failures (truncated, refused, empty replies, provider errors) are not retried, and transport errors are left to
    tenacity on `make_api_call`.

    The decorated method must take the conversation (`list[ChatMessage]`) as its first parameter after `self`, and be
    called with the step as the keyword `adapter`, which the metrics count by.
    Removing this decorator disables the behavior without any other change.

    Raises:
        ValueError: If `max_retries` is negative.
        LLMResponseError: When calling the decorated method, if no valid reply was obtained.
    """
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")

    def decorator(
        func: Callable[Concatenate[S, list[ChatMessage], P], Awaitable[T]],
    ) -> Callable[Concatenate[S, list[ChatMessage], P], Awaitable[T]]:
        @functools.wraps(func)
        async def wrapper(self: S, messages: list[ChatMessage], /, *args: P.args, **kwargs: P.kwargs) -> T:
            conversation = list(messages)
            max_attempts = max_retries + 1
            attempt = 0
            adapter = str(kwargs["adapter"])

            while True:
                attempt += 1
                try:
                    result = await func(self, conversation, *args, **kwargs)
                except LLMResponseError as e:
                    if not e.self_healable:
                        raise

                    extra = {
                        "adapter": adapter,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                        "failure_kind": e.failure_kind.value,
                    }
                    if attempt >= max_attempts:
                        logger.exception(
                            f"LLM {adapter} self-healing exhausted ({attempt}/{max_attempts})", extra=extra
                        )

                        LLMMetrics.record_self_heal(adapter, SelfHealOutcome.EXHAUSTED)
                        raise

                    logger.debug(f"LLM {adapter} reply invalid, retrying ({attempt}/{max_attempts})", extra=extra)
                    conversation = [
                        *conversation,
                        ChatMessage(role="assistant", content=e.raw_text),
                        ChatMessage(
                            role="user",
                            content=(
                                f"Your previous response is invalid: {e.detail}. "
                                "Return only the corrected JSON conforming to the schema."
                            ),
                        ),
                    ]
                else:
                    outcome = SelfHealOutcome.FIRST_TRY
                    if attempt > 1:
                        outcome = SelfHealOutcome.HEALED
                        logger.warning(
                            f"LLM {adapter} self-healing recovered after {attempt} attempts",
                            extra={"adapter": adapter, "attempt": attempt, "max_attempts": max_attempts},
                        )

                    LLMMetrics.record_self_heal(adapter, outcome)
                    return result

        return wrapper

    return decorator
