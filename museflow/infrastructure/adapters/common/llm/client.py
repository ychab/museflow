import difflib
import json
import logging
import time
from collections import defaultdict
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from typing import Any
from typing import Final
from typing import cast

import httpx
from httpx import codes

from pydantic import BaseModel
from pydantic import HttpUrl
from pydantic import ValidationError

from tenacity import before_sleep_log
from tenacity import retry
from tenacity import retry_if_exception
from tenacity import stop_after_attempt
from tenacity import wait_exponential

from museflow.domain.value_objects.llm import LLMUsage
from museflow.infrastructure.adapters.common.llm.exceptions import LLMCreditsExhaustedError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMModelError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMRateLimitError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMRequestError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMResponseError
from museflow.infrastructure.adapters.common.llm.json_schema import JsonSchemaProperty
from museflow.infrastructure.adapters.common.llm.schemas import ChatCompletionError
from museflow.infrastructure.adapters.common.llm.schemas import ChatCompletionRequest
from museflow.infrastructure.adapters.common.llm.schemas import ChatCompletionResponse
from museflow.infrastructure.adapters.common.llm.schemas import ChatMessage
from museflow.infrastructure.adapters.common.llm.schemas import ChatUsage
from museflow.infrastructure.adapters.common.llm.schemas import ErrorResponse
from museflow.infrastructure.adapters.common.llm.schemas import JsonSchemaFormat
from museflow.infrastructure.adapters.common.llm.schemas import ModelCatalogResponse
from museflow.infrastructure.adapters.common.llm.schemas import ProviderPreferences
from museflow.infrastructure.adapters.common.llm.schemas import ReasoningConfig
from museflow.infrastructure.adapters.common.llm.schemas import ResponseFormat
from museflow.infrastructure.adapters.common.llm.schemas import ZdrEndpointsResponse
from museflow.infrastructure.adapters.common.llm.self_heal import self_heal
from museflow.infrastructure.adapters.common.llm.usage import LLMUsageMeter
from museflow.infrastructure.adapters.common.llm.utils import parse_retry_after
from museflow.infrastructure.adapters.common.llm.validation import parse_completion
from museflow.infrastructure.adapters.http import HttpClientMixin
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.adapters.http import WaitRetryAfter
from museflow.infrastructure.observability.telemetry.metrics.llm import LLMMetrics
from museflow.infrastructure.settings.openrouter import LLMSettings
from museflow.infrastructure.settings.openrouter import openrouter_settings
from museflow.infrastructure.utils.text import to_storable

logger = logging.getLogger(__name__)

# The upstream provider's error can be a long JSON document: enough to read the cause
_RAW_ERROR_MAX_LENGTH: Final[int] = 300
# A 402 from this budget lasts only until the requests in flight are billed: OpenRouter sends a Retry-After with it
_IN_FLIGHT_LIMIT_SOURCE: Final[str] = "openrouter_in_flight_budget"


def _is_retryable_error(exception: BaseException) -> bool:
    if isinstance(exception, LLMRateLimitError):
        return False  # Rate limit wait above the max — let it propagate

    if isinstance(exception, httpx.HTTPStatusError):
        status_code = exception.response.status_code
        if status_code == codes.SERVICE_UNAVAILABLE:
            return False  # No provider matches the routing rules (model, ZDR, parameters): retrying won't help
        return status_code in (codes.REQUEST_TIMEOUT, codes.TOO_MANY_REQUESTS) or status_code >= 500

    # Retry network error OR manual retry signal (a 429, or a 402 of the in-flight budget, with its Retry-After)
    if isinstance(exception, (httpx.RequestError, RateLimitRetry)):
        return True

    return False


class OpenRouterClient(HttpClientMixin):
    """Structured chat completions through the OpenRouter gateway, shared by the LLM adapters."""

    def __init__(
        self,
        api_key: str,
        base_url: HttpUrl | None = None,
        timeout: float = 180.0,
        verify_ssl: bool = True,
        max_retry_wait: int = 60,
        zdr: bool = True,
        meter: LLMUsageMeter | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url or openrouter_settings.BASE_URL,
            verify_ssl=verify_ssl,
            timeout=timeout,
        )
        self._api_key = api_key
        self._max_retry_wait = max_retry_wait
        self._zdr = zdr
        # The caller passes its own meter to read it even after the adapter is gone.
        self._meter = meter or LLMUsageMeter()

    def pop_usages(self) -> list[LLMUsage]:
        return self._meter.pop_usages()

    @retry(
        retry=retry_if_exception(_is_retryable_error),
        wait=WaitRetryAfter(fallback=wait_exponential(multiplier=1, min=2, max=60)),
        stop=stop_after_attempt(openrouter_settings.HTTP_MAX_RETRIES),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    async def make_api_call(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(
                method=method.upper(),
                url=f"{str(self._base_url).rstrip('/')}{endpoint}",
                headers=headers,
                params=params,
                json=json_data,
            )
            response.raise_for_status()

        except httpx.HTTPStatusError as e:
            # Without its Retry-After, an in-flight budget 402 is no wait-and-retry case (OpenRouter's errors doc)
            retry_delay = parse_retry_after(e.response) if _is_rate_limited(e.response) else None
            if retry_delay is not None:
                if retry_delay > self._max_retry_wait:
                    logger.warning(
                        f"OpenRouter rate limit wait {retry_delay}s exceeds max {self._max_retry_wait}s, aborting",
                        extra={"retry_delay": retry_delay, "max_retry_wait": self._max_retry_wait},
                    )
                    raise LLMRateLimitError(
                        f"OpenRouter rate limit {retry_delay}s exceeds max wait {self._max_retry_wait}s"
                    ) from e

                logger.debug(
                    f"OpenRouter rate limit ({e.response.status_code}), retrying in {retry_delay} seconds",
                    extra={"status_code": e.response.status_code, "retry_delay": retry_delay},
                )
                # A second more: the header counts whole seconds, rounded down
                raise RateLimitRetry(delay=retry_delay + 1) from e

            raise

        return cast(dict[str, Any], to_storable(response.json()))

    async def check_models(self, steps: Mapping[str, LLMSettings]) -> None:
        """Fails fast on a misconfigured model, before any paid call, against OpenRouter's public listings.

        Each step's model and fallbacks must exist and support the parameters the step sends; with ZDR on, they must
        also have a Zero Data Retention endpoint supporting them. This is a necessary condition only: OpenRouter picks
        the provider endpoint at request time.

        Raises:
            LLMModelError: If a model is unknown, lacks a required parameter, rejects the step's reasoning effort or,
                with ZDR on, has no ZDR endpoint.
        """
        response_data = await self.make_api_call(method="GET", endpoint="/models")
        catalog = {model.id: model for model in ModelCatalogResponse.model_validate(response_data).data}

        for step, llm in steps.items():
            for model_id in [llm.MODEL, *llm.FALLBACK_MODELS]:
                # Routing shortcuts (`:nitro`, `:floor`, `:online`…) are not listed: check the base model instead
                model = catalog.get(model_id) or catalog.get(model_id.partition(":")[0])
                if model is None:
                    suggestions = difflib.get_close_matches(model_id, catalog, n=1)
                    hint = (
                        f" Did you mean '{suggestions[0]}'?" if suggestions else " See https://openrouter.ai/models."
                    )
                    raise LLMModelError(
                        f"Unknown OpenRouter model '{model_id}' for the {step} step.{hint}", step=step, model=model_id
                    )

                missing = [param for param in _required_parameters(llm) if param not in model.supported_parameters]
                if missing:
                    raise LLMModelError(
                        f"OpenRouter model '{model_id}' for the {step} step does not support: {', '.join(missing)}.",
                        step=step,
                        model=model_id,
                    )

                # Not every model accepts every effort; a catalogue entry without the list is not checked.
                efforts = model.reasoning.supported_efforts if model.reasoning else []
                if efforts and llm.REASONING_EFFORT not in efforts:
                    raise LLMModelError(
                        f"OpenRouter model '{model_id}' for the {step} step does not support the "
                        f"'{llm.REASONING_EFFORT}' reasoning effort (supported: {', '.join(efforts)}).",
                        step=step,
                        model=model_id,
                    )

        if self._zdr:
            await self._check_zdr_endpoints(steps)

        logger.debug(f"OpenRouter models checked for steps: {', '.join(steps)}")

    async def complete[T: BaseModel](
        self,
        messages: list[ChatMessage],
        /,
        *,
        response_model: type[T],
        schema: JsonSchemaProperty,
        llm: LLMSettings,
        adapter: str,
    ) -> T:
        """Sends the conversation and parses the reply into `response_model`, constrained by `schema`.

        Raises:
            LLMRateLimitError: If OpenRouter keeps rate-limiting past the retry budget.
            LLMRequestError: If OpenRouter rejects the request, e.g. 503 when no provider endpoint serves the model
                with the required parameters and data policy.
            LLMResponseError: If the reply is unusable, self-healing included.
            httpx.RequestError: If OpenRouter stays unreachable past the retry budget.
        """
        try:
            return await self._complete(
                messages, response_model=response_model, schema=schema, llm=llm, adapter=adapter
            )
        except (LLMRateLimitError, LLMRequestError, LLMResponseError, httpx.RequestError) as e:
            # Out of the self-healing: a reply the model corrected is no error
            LLMMetrics.record_error(_to_error_type(e))
            raise

    @self_heal()
    async def _complete[T: BaseModel](
        self,
        messages: list[ChatMessage],
        /,
        *,
        response_model: type[T],
        schema: JsonSchemaProperty,
        llm: LLMSettings,
        adapter: str,
    ) -> T:
        request = ChatCompletionRequest(
            model=llm.MODEL,
            models=[llm.MODEL, *llm.FALLBACK_MODELS] if llm.FALLBACK_MODELS else None,
            messages=messages,
            response_format=ResponseFormat(json_schema=JsonSchemaFormat(name=response_model.__name__, schema_=schema)),
            max_tokens=llm.MAX_TOKENS,
            temperature=llm.TEMPERATURE,
            reasoning=ReasoningConfig(effort=llm.REASONING_EFFORT),
            provider=ProviderPreferences(zdr=self._zdr),
        )
        started_at = time.monotonic()

        try:
            response_data = await self.make_api_call(
                method="POST",
                endpoint="/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json_data=request.model_dump(exclude_none=True, by_alias=True),
            )
        except RateLimitRetry as e:
            raise LLMRateLimitError(f"OpenRouter rate limit exceeded after max retries ({adapter})") from e
        except httpx.HTTPStatusError as e:
            status_code = e.response.status_code
            if status_code == codes.TOO_MANY_REQUESTS:
                raise LLMRateLimitError(f"OpenRouter rate limit exceeded after max retries ({adapter})") from e

            error = _parse_error(e.response)
            limit_source = error.metadata.limit_source if error and error.metadata else None
            if status_code in (codes.PAYMENT_REQUIRED, codes.FORBIDDEN) and limit_source not in (
                None,
                _IN_FLIGHT_LIMIT_SOURCE,
            ):
                # Every user's paid calls fail alike from now on: the operator must act, not the user
                logger.error(
                    f"OpenRouter credits spent ({limit_source}) on {adapter}: top up the key or raise its cap",
                    extra={"status_code": status_code, "adapter": adapter, "limit_source": limit_source},
                )
                raise LLMCreditsExhaustedError(
                    f"OpenRouter credits spent ({limit_source}): {_error_message(e.response, error)}",
                    adapter=adapter,
                    model=llm.MODEL,
                    status_code=status_code,
                ) from e

            # The message travels in the exception: no traceback for a rejection OpenRouter explains
            logger.warning(
                f"OpenRouter API error {status_code} on {adapter} ({llm.MODEL})",
                extra={"status_code": status_code, "adapter": adapter, "model": llm.MODEL},
            )
            raise LLMRequestError(
                f"OpenRouter rejected the {adapter} request for model '{llm.MODEL}' "
                f"({status_code}): {_error_message(e.response, error)}",
                adapter=adapter,
                model=llm.MODEL,
                status_code=status_code,
                moderated=(
                    status_code == codes.FORBIDDEN
                    and error is not None
                    and error.metadata is not None
                    and bool(error.metadata.reasons)
                ),
            ) from e

        duration = timedelta(seconds=time.monotonic() - started_at)
        envelope = ChatCompletionResponse.model_validate(response_data)
        model = envelope.model or llm.MODEL
        usage = envelope.usage or ChatUsage()
        logger.debug(
            f"LLM {adapter} reply from {model} (cost: {usage.cost})",
            extra={"adapter": adapter, "model": model, "cost": usage.cost},
        )
        # Counted before parsing: an unusable reply is billed too
        self._meter.add(adapter, model, llm.REASONING_EFFORT, usage, duration)

        if envelope.usage is not None:
            LLMMetrics.record_usage(
                adapter, model, usage.prompt_tokens, usage.completion_tokens, usage.cost or Decimal(0)
            )

        return parse_completion(envelope, response_model, adapter)

    async def _check_zdr_endpoints(self, steps: Mapping[str, LLMSettings]) -> None:
        response_data = await self.make_api_call(method="GET", endpoint="/endpoints/zdr")
        zdr_parameters: dict[str, set[str]] = defaultdict(set)

        for endpoint in ZdrEndpointsResponse.model_validate(response_data).data:
            zdr_parameters[endpoint.model_id].update(endpoint.supported_parameters)

        for step, llm in steps.items():
            for model_id in [llm.MODEL, *llm.FALLBACK_MODELS]:
                listed_id = model_id if model_id in zdr_parameters else model_id.partition(":")[0]
                if listed_id not in zdr_parameters:
                    raise LLMModelError(
                        f"OpenRouter model '{model_id}' for the {step} step has no Zero Data Retention endpoint. "
                        f"Pick another model (GET {str(self._base_url).rstrip('/')}/endpoints/zdr lists them) "
                        "or set OPENROUTER_ZDR=false.",
                        step=step,
                        model=model_id,
                    )

                missing = [param for param in _required_parameters(llm) if param not in zdr_parameters[listed_id]]
                if missing:
                    raise LLMModelError(
                        f"OpenRouter model '{model_id}' for the {step} step does not support on its Zero Data "
                        f"Retention endpoints: {', '.join(missing)}.",
                        step=step,
                        model=model_id,
                    )


def _to_error_type(error: LLMRateLimitError | LLMRequestError | LLMResponseError | httpx.RequestError) -> str:
    """The `error.type` of the metric: a closed list, never the message, which may quote the request."""
    match error:
        case LLMCreditsExhaustedError():
            return "credits_exhausted"
        case LLMRequestError():
            return "request_rejected"
        case LLMRateLimitError():
            return "rate_limited"
        case LLMResponseError():
            return error.failure_kind
        case _:
            return "unreachable"


def _required_parameters(llm: LLMSettings) -> list[str]:
    """Parameters the request carries for this step, which `require_parameters` makes mandatory for the provider."""
    optional = {
        "temperature": llm.TEMPERATURE is not None,
        "max_tokens": llm.MAX_TOKENS is not None,
    }
    return ["structured_outputs", "reasoning", *(name for name, sent in optional.items() if sent)]


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code == codes.TOO_MANY_REQUESTS:
        return True

    if response.status_code != codes.PAYMENT_REQUIRED:
        return False

    error = _parse_error(response)
    return error is not None and error.metadata is not None and error.metadata.limit_source == _IN_FLIGHT_LIMIT_SOURCE


def _parse_error(response: httpx.Response) -> ChatCompletionError | None:
    try:
        return ErrorResponse.model_validate_json(response.content).error
    except ValidationError:
        return None


def _error_message(response: httpx.Response, error: ChatCompletionError | None) -> str:
    if error is None:
        message = response.text
    else:
        # OpenRouter's own message is often generic ("Provider returned error"): the cause is in the provider's error
        message = error.message
        metadata = error.metadata

        if metadata is not None and metadata.raw is not None:
            raw = metadata.raw if isinstance(metadata.raw, str) else json.dumps(metadata.raw)
            message += f" ({metadata.provider_name or 'provider'}: {raw[:_RAW_ERROR_MAX_LENGTH]})"

    if response.status_code == codes.UNAUTHORIZED:
        # OpenRouter answers "Missing Authentication header" to an invalid key too
        message = f"{message.rstrip('.')}. Check OPENROUTER_API_KEY."

    return message
