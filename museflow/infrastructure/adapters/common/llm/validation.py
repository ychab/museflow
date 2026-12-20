import json
import logging
from typing import Final

from pydantic import BaseModel
from pydantic import ValidationError

from museflow.infrastructure.adapters.common.llm.exceptions import LLMFailureKind
from museflow.infrastructure.adapters.common.llm.exceptions import LLMResponseError
from museflow.infrastructure.adapters.common.llm.schemas import ChatCompletionResponse
from museflow.infrastructure.utils.text import to_storable

logger = logging.getLogger(__name__)

_LENGTH_FINISH_REASON: Final[str] = "length"
_REFUSAL_FINISH_REASON: Final[str] = "content_filter"
_RAW_PREVIEW_LENGTH: Final[int] = 200
_DETAIL_LENGTH: Final[int] = 500


def parse_completion[T: BaseModel](envelope: ChatCompletionResponse, response_model: type[T], adapter: str) -> T:
    """Turns the reply of a chat completion into `response_model`.

    Fails early and explicitly on provider errors, empty, refused, truncated (`length`), non-JSON or schema-violating
    replies. Every failure is logged as a WARNING; the start of the reply only at DEBUG, since it may quote the user's
    taste.

    Raises:
        LLMResponseError: If the reply is unusable.
    """
    try:
        return _parse(envelope, response_model, adapter)
    except LLMResponseError as e:
        extra = {"adapter": adapter, "failure_kind": e.failure_kind.value, "finish_reason": e.finish_reason}
        logger.warning(f"LLM {adapter} response unusable ({e.failure_kind})", extra=extra)
        logger.debug(
            f"LLM {adapter} unusable response preview",
            extra={**extra, "raw_preview": e.raw_text[:_RAW_PREVIEW_LENGTH]},
        )
        raise


def _summarize_validation_error(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in err['loc']) or '<root>'}: {err['msg']}"
        for err in error.errors(include_input=False, include_url=False)
    )


def _invalid_response(
    adapter: str,
    failure_kind: LLMFailureKind,
    detail: str,
    raw_text: str,
    finish_reason: str | None,
) -> LLMResponseError:
    detail = detail[:_DETAIL_LENGTH]
    return LLMResponseError(
        f"Invalid LLM response ({failure_kind}): {detail}",
        adapter=adapter,
        failure_kind=failure_kind,
        finish_reason=finish_reason,
        raw_text=raw_text,
        detail=detail,
    )


def _parse[T: BaseModel](envelope: ChatCompletionResponse, response_model: type[T], adapter: str) -> T:
    if envelope.error is not None:
        raise LLMResponseError(
            f"LLM provider error: {envelope.error.message}",
            adapter=adapter,
            failure_kind=LLMFailureKind.PROVIDER_ERROR,
            detail=envelope.error.message[:_DETAIL_LENGTH],
        )

    if not envelope.choices:
        raise LLMResponseError("LLM returned no choices", adapter=adapter, failure_kind=LLMFailureKind.NO_CHOICES)

    choice = envelope.choices[0]
    finish_reason = choice.finish_reason
    message = choice.message

    if finish_reason == _REFUSAL_FINISH_REASON or (message is not None and message.refusal):
        raise LLMResponseError(
            "LLM refused to answer",
            adapter=adapter,
            failure_kind=LLMFailureKind.REFUSED,
            finish_reason=finish_reason,
            detail=(message.refusal or "") if message else "",
        )

    if finish_reason == _LENGTH_FINISH_REASON:
        raise LLMResponseError(
            "LLM response truncated (length)",
            adapter=adapter,
            failure_kind=LLMFailureKind.TRUNCATED,
            finish_reason=finish_reason,
        )

    if message is None or not message.content:
        raise LLMResponseError(
            "LLM returned an empty response",
            adapter=adapter,
            failure_kind=LLMFailureKind.EMPTY_RESPONSE,
            finish_reason=finish_reason,
        )

    raw_text = message.content
    try:
        return response_model.model_validate(to_storable(json.loads(raw_text)))
    # A reply nested too deep, in the decoder or in the cleaning
    except (json.JSONDecodeError, RecursionError) as e:
        raise _invalid_response(adapter, LLMFailureKind.INVALID_JSON, str(e), raw_text, finish_reason) from e
    except ValidationError as e:
        raise _invalid_response(
            adapter, LLMFailureKind.SCHEMA_VIOLATION, _summarize_validation_error(e), raw_text, finish_reason
        ) from e
