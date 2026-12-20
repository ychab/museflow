import dataclasses
import json
import logging
from collections.abc import AsyncGenerator
from collections.abc import Iterable
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest import mock

import httpx
from httpx import codes

from pydantic import BaseModel
from pydantic import HttpUrl

import pytest
from opentelemetry.sdk.metrics.export import HistogramDataPoint
from opentelemetry.sdk.metrics.export import NumberDataPoint
from pytest_httpx import HTTPXMock

from museflow.domain.enums import ReasoningEffort
from museflow.domain.value_objects.llm import LLMUsage
from museflow.infrastructure.adapters.common.llm.client import OpenRouterClient
from museflow.infrastructure.adapters.common.llm.client import _is_retryable_error
from museflow.infrastructure.adapters.common.llm.exceptions import LLMCreditsExhaustedError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMModelError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMRateLimitError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMRequestError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMResponseError
from museflow.infrastructure.adapters.common.llm.json_schema import JsonSchemaProperty
from museflow.infrastructure.adapters.common.llm.schemas import ChatMessage
from museflow.infrastructure.adapters.common.llm.usage import LLMUsageMeter
from museflow.infrastructure.adapters.http import RateLimitRetry
from museflow.infrastructure.settings.openrouter import LLMSettings

from tests.conftest import MetricsCollector

URL = "https://openrouter.test/api/v1/chat/completions"
MODELS_URL = "https://openrouter.test/api/v1/models"
ZDR_URL = "https://openrouter.test/api/v1/endpoints/zdr"

VALID_RESPONSE: dict[str, Any] = {
    "model": "google/gemini-2.5-flash",
    "choices": [{"message": {"role": "assistant", "content": '{"value": 42}'}, "finish_reason": "stop"}],
}
INVALID_RESPONSE: dict[str, Any] = {
    "model": "google/gemini-2.5-flash",
    "choices": [{"message": {"role": "assistant", "content": '{"value": "nope"}'}, "finish_reason": "stop"}],
}
CATALOG: dict[str, Any] = {
    "data": [
        {
            "id": "google/gemini-2.5-flash",
            "supported_parameters": ["structured_outputs", "reasoning", "temperature"],
            "reasoning": {"supported_efforts": ["high", "medium", "low"], "default_effort": "medium"},
        },
        # No effort list: the effort is not checked
        {"id": "openai/gpt-5-mini", "supported_parameters": ["structured_outputs", "reasoning", "temperature"]},
        {"id": "mistralai/mistral-small", "supported_parameters": ["structured_outputs", "reasoning"]},
        {"id": "anthropic/claude-sonnet-4.5", "supported_parameters": ["structured_outputs", "reasoning"]},
        {"id": "openai/gpt-4o-mini", "supported_parameters": ["structured_outputs"]},  # does not reason
        {"id": "meta-llama/llama-3-8b-instruct"},
    ]
}
ZDR_ENDPOINTS: dict[str, Any] = {
    "data": [
        {"model_id": "google/gemini-2.5-flash", "supported_parameters": ["structured_outputs", "reasoning"]},
        {"model_id": "google/gemini-2.5-flash", "supported_parameters": ["temperature"]},
        {"model_id": "openai/gpt-5-mini", "supported_parameters": ["structured_outputs", "reasoning", "temperature"]},
        {"model_id": "mistralai/mistral-small", "supported_parameters": ["max_tokens"]},
    ]
}
SCHEMA = JsonSchemaProperty.object({"value": JsonSchemaProperty.integer()})


class Answer(BaseModel):
    value: int


class TestOpenRouterClient:
    @pytest.fixture
    async def client(self) -> AsyncGenerator[OpenRouterClient]:
        async with OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl("https://openrouter.test/api/v1/"),
            max_retry_wait=5,
        ) as client:
            yield client

    @pytest.fixture
    async def client_without_zdr(self) -> AsyncGenerator[OpenRouterClient]:
        async with OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl("https://openrouter.test/api/v1/"),
            zdr=False,
        ) as client:
            yield client

    @pytest.fixture
    def meter(self) -> LLMUsageMeter:
        return LLMUsageMeter()

    @pytest.fixture
    async def metered_client(self, meter: LLMUsageMeter) -> AsyncGenerator[OpenRouterClient]:
        async with OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl("https://openrouter.test/api/v1/"),
            meter=meter,
        ) as client:
            yield client

    @pytest.fixture
    def llm(self) -> LLMSettings:
        return LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW)

    @pytest.fixture
    def messages(self) -> list[ChatMessage]:
        return [ChatMessage(role="user", content="prompt")]

    @pytest.fixture
    def mock_tenacity_sleep(self) -> Iterable[mock.AsyncMock]:
        retry_controller = OpenRouterClient.make_api_call.retry
        original_sleep = retry_controller.sleep

        retry_controller.sleep = mock.AsyncMock(return_value=None)
        yield retry_controller.sleep
        retry_controller.sleep = original_sleep

    async def test__complete__nominal(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=VALID_RESPONSE)

        result = await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert result == Answer(value=42)
        request = httpx_mock.get_requests()[0]
        assert request.headers["Authorization"] == "Bearer dummy-api-key"
        assert json.loads(request.content) == {
            "model": "google/gemini-2.5-flash",
            "messages": [{"role": "user", "content": "prompt"}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "Answer", "strict": True, "schema": SCHEMA.model_dump(exclude_none=True)},
            },
            "reasoning": {"effort": "low"},  # always sent
            "provider": {"require_parameters": True, "zdr": True, "data_collection": "deny"},
        }

    async def test__complete__sends_step_tuning(
        self,
        client: OpenRouterClient,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=VALID_RESPONSE)
        llm = LLMSettings(
            MODEL="google/gemini-2.5-flash",
            MAX_TOKENS=2000,
            REASONING_EFFORT=ReasoningEffort.LOW,
            TEMPERATURE=0.3,
            FALLBACK_MODELS=["openai/gpt-5-mini"],
        )

        await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["models"] == ["google/gemini-2.5-flash", "openai/gpt-5-mini"]
        assert body["max_tokens"] == 2000
        assert body["reasoning"] == {"effort": "low"}
        assert body["temperature"] == 0.3

    async def test__complete__zdr_disabled(
        self,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=VALID_RESPONSE)

        async with OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl("https://openrouter.test/api/v1/"),
            zdr=False,
        ) as client:
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["provider"] == {"require_parameters": True, "zdr": False, "data_collection": "deny"}

    async def test__complete__self_heals_invalid_reply(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=INVALID_RESPONSE)
        httpx_mock.add_response(url=URL, method="POST", json=VALID_RESPONSE)

        result = await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert result == Answer(value=42)
        retried = json.loads(httpx_mock.get_requests()[1].content)
        assert [message["role"] for message in retried["messages"]] == ["user", "assistant", "user"]

    async def test__complete__records_usage_of_every_reply(
        self,
        metered_client: OpenRouterClient,
        meter: LLMUsageMeter,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
    ) -> None:
        usage = {
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "completion_tokens_details": {"reasoning_tokens": 30},
            "cost": 0.0015,
        }
        httpx_mock.add_response(url=URL, method="POST", json={**INVALID_RESPONSE, "usage": usage})
        httpx_mock.add_response(url=URL, method="POST", json={**VALID_RESPONSE, "usage": usage})

        with caplog.at_level(logging.DEBUG):
            await metered_client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        [recorded] = meter.run_usages
        assert recorded.duration > timedelta(0)
        assert dataclasses.replace(recorded, duration=timedelta(0)) == LLMUsage(
            step="test",
            model="google/gemini-2.5-flash",
            reasoning_effort=ReasoningEffort.LOW,
            calls=2,
            prompt_tokens=200,
            completion_tokens=80,
            reasoning_tokens=60,
            cost=Decimal("0.0030"),
        )
        costs = [record.__dict__["cost"] for record in caplog.records if "cost" in record.__dict__]
        assert costs == [Decimal("0.0015"), Decimal("0.0015")]

        points = collect_metrics()
        [cost] = points["museflow.llm.cost"]
        assert isinstance(cost, NumberDataPoint)
        assert cost.value == pytest.approx(0.003)
        assert cost.attributes == {
            "museflow.llm.step": "test",
            "gen_ai.response.model": "google/gemini-2.5-flash",
        }
        input_tokens, output_tokens = points["gen_ai.client.token.usage"]
        assert isinstance(input_tokens, HistogramDataPoint)
        assert (input_tokens.count, input_tokens.sum) == (2, 200)
        assert input_tokens.attributes == {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openrouter",
            "gen_ai.response.model": "google/gemini-2.5-flash",
            "gen_ai.token.type": "input",
        }
        # The reasoning tokens are part of the output already
        assert isinstance(output_tokens, HistogramDataPoint)
        assert (output_tokens.count, output_tokens.sum) == (2, 80)
        assert output_tokens.attributes == {**input_tokens.attributes, "gen_ai.token.type": "output"}
        # The model corrected its first reply: no call was lost
        assert "museflow.llm.errors" not in points

    async def test__complete__metrics__fallback_model(
        self,
        client: OpenRouterClient,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={**VALID_RESPONSE, "model": "openai/gpt-5-mini", "usage": {"prompt_tokens": 100, "cost": 0.001}},
        )
        llm = LLMSettings(
            MODEL="google/gemini-2.5-flash",
            REASONING_EFFORT=ReasoningEffort.LOW,
            FALLBACK_MODELS=["openai/gpt-5-mini"],
        )

        await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        [cost] = collect_metrics()["museflow.llm.cost"]
        assert cost.attributes == {"museflow.llm.step": "test", "gen_ai.response.model": "openai/gpt-5-mini"}

    async def test__complete__metrics__usage_without_cost(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json={**VALID_RESPONSE, "usage": {"prompt_tokens": 100}})

        result = await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert result == Answer(value=42)
        points = collect_metrics()
        [cost] = points["museflow.llm.cost"]
        assert isinstance(cost, NumberDataPoint)
        assert cost.value == 0
        input_tokens, _ = points["gen_ai.client.token.usage"]
        assert isinstance(input_tokens, HistogramDataPoint)
        assert input_tokens.sum == 100

    @pytest.mark.parametrize(
        ("response", "expected_error", "expected_type"),
        [
            pytest.param(
                {
                    "status_code": codes.PAYMENT_REQUIRED,
                    "json": {
                        "error": {
                            "code": 402,
                            "message": "Insufficient credits",
                            "metadata": {"limit_source": "openrouter_credits"},
                        }
                    },
                },
                LLMCreditsExhaustedError,
                "credits_exhausted",
                id="credits_exhausted",
            ),
            pytest.param(
                {"status_code": codes.BAD_REQUEST, "text": "Invalid request"},
                LLMRequestError,
                "request_rejected",
                id="request_rejected",
            ),
            pytest.param(
                {"status_code": codes.TOO_MANY_REQUESTS, "headers": {"Retry-After": "10"}},
                LLMRateLimitError,
                "rate_limited",
                id="rate_limited",
            ),
            pytest.param({"json": {"choices": []}}, LLMResponseError, "no_choices", id="not_self_healable"),
            pytest.param({"json": INVALID_RESPONSE}, LLMResponseError, "schema_violation", id="self_heal_exhausted"),
        ],
    )
    async def test__complete__metrics__error(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        response: dict[str, Any],
        expected_error: type[Exception],
        expected_type: str,
        httpx_mock: HTTPXMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", is_reusable=True, **response)

        with pytest.raises(expected_error):
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        # Once per call lost, whatever the attempts
        [error] = collect_metrics()["museflow.llm.errors"]
        assert isinstance(error, NumberDataPoint)
        assert error.value == 1
        assert error.attributes == {"error.type": expected_type}

    async def test__complete__metrics__unreachable(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        httpx_mock.add_exception(httpx.ConnectError("Connection refused"), url=URL, is_reusable=True)

        with pytest.raises(httpx.ConnectError):
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert len(httpx_mock.get_requests()) > 1
        [error] = collect_metrics()["museflow.llm.errors"]
        assert isinstance(error, NumberDataPoint)
        assert error.value == 1
        assert error.attributes == {"error.type": "unreachable"}

    async def test__complete__unstorable_model__replaced(
        self,
        metered_client: OpenRouterClient,
        meter: LLMUsageMeter,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json={**VALID_RESPONSE, "model": "some\x00model"})

        await metered_client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        [recorded] = meter.run_usages
        assert recorded.model == "some model"

    async def test__complete__reply_without_model_nor_usage__records_a_free_call(
        self,
        metered_client: OpenRouterClient,
        meter: LLMUsageMeter,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        collect_metrics: MetricsCollector,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json={"choices": VALID_RESPONSE["choices"]})

        await metered_client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        [recorded] = meter.run_usages
        assert dataclasses.replace(recorded, duration=timedelta(0)) == LLMUsage(
            step="test", model="google/gemini-2.5-flash", reasoning_effort=ReasoningEffort.LOW, calls=1
        )
        # No cost nor tokens: zeros would drag the tokens per call down
        assert collect_metrics().keys() == {"museflow.llm.self_heal"}

    async def test__complete__records_the_reasoning_effort(
        self,
        metered_client: OpenRouterClient,
        meter: LLMUsageMeter,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=VALID_RESPONSE)

        await metered_client.complete(
            messages,
            response_model=Answer,
            schema=SCHEMA,
            llm=llm.model_copy(update={"REASONING_EFFORT": ReasoningEffort.HIGH}),
            adapter="test",
        )

        [recorded] = meter.run_usages
        assert recorded.reasoning_effort == ReasoningEffort.HIGH

    async def test__complete__rejected__records_nothing(
        self,
        metered_client: OpenRouterClient,
        meter: LLMUsageMeter,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.PAYMENT_REQUIRED,
            json={"error": {"code": 402, "message": "Insufficient credits"}},
        )

        with pytest.raises(LLMRequestError):
            await metered_client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert meter.run_usages == []

    async def test__complete__429_with_retry_after__waits_it_once_and_retries(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(
            url=URL, method="POST", status_code=codes.TOO_MANY_REQUESTS, headers={"Retry-After": "3"}
        )
        httpx_mock.add_response(url=URL, method="POST", json=VALID_RESPONSE)

        with caplog.at_level(logging.WARNING):
            result = await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert result == Answer(value=42)
        mock_tenacity_sleep.assert_awaited_once_with(4)
        assert caplog.messages == [
            "OpenRouter error 429 on POST /api/v1/chat/completions, attempt 1/10, retrying in 4s"
        ]

    async def test__complete__429_with_retry_after_above_max__raises_rate_limit(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL, method="POST", status_code=codes.TOO_MANY_REQUESTS, headers={"Retry-After": "10"}
        )

        with pytest.raises(LLMRateLimitError, match="exceeds max wait 5s"):
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert len(httpx_mock.get_requests()) == 1
        mock_tenacity_sleep.assert_not_awaited()

    @pytest.mark.parametrize("headers", [{"Retry-After": "1"}, {}], ids=["with_retry_after", "without_retry_after"])
    async def test__complete__429_exhausted__raises_rate_limit(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        headers: dict[str, str],
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL, method="POST", status_code=codes.TOO_MANY_REQUESTS, headers=headers, is_reusable=True
        )

        with pytest.raises(LLMRateLimitError, match="after max retries"):
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert len(httpx_mock.get_requests()) > 1

    async def test__complete__503__raises_request_error_without_retry(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.SERVICE_UNAVAILABLE,
            json={"error": {"code": 503, "message": "No available model provider meets your routing requirements"}},
        )

        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert exc_info.value.status_code == codes.SERVICE_UNAVAILABLE
        assert exc_info.value.model == "google/gemini-2.5-flash"
        assert exc_info.value.adapter == "test"
        assert "google/gemini-2.5-flash" in str(exc_info.value)
        assert "routing requirements" in str(exc_info.value)
        assert len(httpx_mock.get_requests()) == 1

    async def test__complete__4xx_without_json_body__uses_raw_text(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", status_code=codes.FORBIDDEN, text="Forbidden")

        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert str(exc_info.value).endswith("(403): Forbidden")
        assert exc_info.value.moderated is False

    @pytest.mark.parametrize(
        ("raw", "expected_cause"),
        [
            pytest.param(
                "Request contains an invalid argument.",
                "(Google AI Studio: Request contains an invalid argument.)",
                id="raw_text",
            ),
            pytest.param(
                {"error": {"code": 400, "status": "INVALID_ARGUMENT"}},
                '(Google AI Studio: {"error": {"code": 400, "status": "INVALID_ARGUMENT"}})',
                id="raw_json",
            ),
            pytest.param("x" * 500, f"(Google AI Studio: {'x' * 300})", id="raw_cut"),
        ],
    )
    async def test__complete__4xx_with_provider_error__adds_the_cause(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        raw: str | dict[str, Any],
        expected_cause: str,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.BAD_REQUEST,
            json={
                "error": {
                    "code": 400,
                    "message": "Provider returned error",
                    "metadata": {"raw": raw, "provider_name": "Google AI Studio"},
                }
            },
        )

        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert str(exc_info.value).endswith(f"(400): Provider returned error {expected_cause}")

    async def test__complete__4xx_with_metadata_without_raw__keeps_the_message(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.BAD_REQUEST,
            json={"error": {"code": 400, "message": "Invalid request", "metadata": {"provider_name": "Anthropic"}}},
        )

        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert str(exc_info.value).endswith("(400): Invalid request")

    @pytest.mark.parametrize(
        ("body", "expected_end"),
        [
            pytest.param(
                {"json": {"error": {"code": 401, "message": "Missing Authentication header"}}},
                "(401): Missing Authentication header. Check OPENROUTER_API_KEY.",
                id="json",
            ),
            pytest.param(
                {"json": {"error": {"code": 401, "message": "Invalid key."}}},
                "(401): Invalid key. Check OPENROUTER_API_KEY.",
                id="json_with_period",
            ),
            pytest.param({"text": "Unauthorized"}, "(401): Unauthorized. Check OPENROUTER_API_KEY.", id="no_json"),
        ],
    )
    async def test__complete__401__adds_the_api_key_hint(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        body: dict[str, Any],
        expected_end: str,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", status_code=codes.UNAUTHORIZED, **body)

        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert str(exc_info.value).endswith(expected_end)

    @pytest.mark.parametrize(
        ("error", "expected_moderated"),
        [
            pytest.param(
                {
                    "code": 403,
                    "message": "Input was flagged by moderation",
                    "metadata": {"reasons": ["violence"], "flagged_input": "a track title", "provider_name": "OpenAI"},
                },
                True,
                id="moderation",
            ),
            pytest.param(
                {"code": 403, "message": "Key limit exceeded (total limit). $0.00 of $0.00 used; does not reset."},
                False,
                id="key_limit",
            ),
        ],
    )
    async def test__complete__403__flags_moderation_only(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        error: dict[str, Any],
        expected_moderated: bool,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", status_code=codes.FORBIDDEN, json={"error": error})

        with pytest.raises(LLMRequestError) as exc_info:
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert exc_info.value.moderated is expected_moderated
        assert "a track title" not in str(exc_info.value)

    async def test__complete__4xx__logs_without_traceback(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", status_code=codes.UNAUTHORIZED, text="Unauthorized")

        with caplog.at_level(logging.WARNING), pytest.raises(LLMRequestError):
            await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        record = next(r for r in caplog.records if r.message == f"OpenRouter API error 401 on test ({llm.MODEL})")
        assert record.levelname == "WARNING"
        assert record.exc_info is None

    async def test__complete__5xx__retries_then_succeeds(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        messages: list[ChatMessage],
        httpx_mock: HTTPXMock,
        mock_tenacity_sleep: mock.AsyncMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", status_code=codes.BAD_GATEWAY)
        httpx_mock.add_response(url=URL, method="POST", json=VALID_RESPONSE)

        result = await client.complete(messages, response_model=Answer, schema=SCHEMA, llm=llm, adapter="test")

        assert result == Answer(value=42)

    async def test__check_models__nominal(self, client: OpenRouterClient, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(url=MODELS_URL, method="GET", json=CATALOG)
        httpx_mock.add_response(url=ZDR_URL, method="GET", json=ZDR_ENDPOINTS)
        llm = LLMSettings(
            MODEL="google/gemini-2.5-flash",
            REASONING_EFFORT=ReasoningEffort.LOW,
            TEMPERATURE=0.3,
            FALLBACK_MODELS=["openai/gpt-5-mini:nitro"],
        )

        await client.check_models(
            {"enricher": llm, "advisor": LLMSettings(MODEL="openai/gpt-5-mini", REASONING_EFFORT=ReasoningEffort.LOW)}
        )

        assert len(httpx_mock.get_requests()) == 2
        assert all("Authorization" not in request.headers for request in httpx_mock.get_requests())

    async def test__check_models__zdr_off__skips_zdr_endpoints(
        self,
        client_without_zdr: OpenRouterClient,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=MODELS_URL, method="GET", json=CATALOG)

        await client_without_zdr.check_models(
            {"enricher": LLMSettings(MODEL="anthropic/claude-sonnet-4.5", REASONING_EFFORT=ReasoningEffort.LOW)}
        )

        assert [request.url for request in httpx_mock.get_requests()] == [MODELS_URL]

    @pytest.mark.parametrize(
        ("llm", "expected_model", "expected_message"),
        [
            pytest.param(
                LLMSettings(
                    MODEL="google/gemini-2.5-flash",
                    REASONING_EFFORT=ReasoningEffort.LOW,
                    FALLBACK_MODELS=["anthropic/claude-sonnet-4.5"],
                ),
                "anthropic/claude-sonnet-4.5",
                "OpenRouter model 'anthropic/claude-sonnet-4.5' for the enricher step has no Zero Data Retention "
                "endpoint. Pick another model (GET https://openrouter.test/api/v1/endpoints/zdr lists them) "
                "or set OPENROUTER_ZDR=false.",
                id="no_zdr_endpoint",
            ),
            pytest.param(
                LLMSettings(MODEL="mistralai/mistral-small", REASONING_EFFORT=ReasoningEffort.LOW),
                "mistralai/mistral-small",
                "OpenRouter model 'mistralai/mistral-small' for the enricher step does not support on its Zero Data "
                "Retention endpoints: structured_outputs, reasoning.",
                id="zdr_endpoint_missing_parameter",
            ),
        ],
    )
    async def test__check_models__zdr_invalid(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        expected_model: str,
        expected_message: str,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=MODELS_URL, method="GET", json=CATALOG)
        httpx_mock.add_response(url=ZDR_URL, method="GET", json=ZDR_ENDPOINTS)

        with pytest.raises(LLMModelError) as exc_info:
            await client.check_models({"enricher": llm})

        assert str(exc_info.value) == expected_message
        assert exc_info.value.step == "enricher"
        assert exc_info.value.model == expected_model

    @pytest.mark.parametrize(
        ("llm", "expected_model", "expected_message"),
        [
            pytest.param(
                LLMSettings(MODEL="google/gemni-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
                "google/gemni-2.5-flash",
                "Unknown OpenRouter model 'google/gemni-2.5-flash' for the enricher step. "
                "Did you mean 'google/gemini-2.5-flash'?",
                id="typo",
            ),
            pytest.param(
                LLMSettings(
                    MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW, FALLBACK_MODELS=["foo"]
                ),
                "foo",
                "Unknown OpenRouter model 'foo' for the enricher step. See https://openrouter.ai/models.",
                id="unknown_fallback",
            ),
            pytest.param(
                LLMSettings(MODEL="meta-llama/llama-3-8b-instruct", REASONING_EFFORT=ReasoningEffort.LOW),
                "meta-llama/llama-3-8b-instruct",
                "OpenRouter model 'meta-llama/llama-3-8b-instruct' for the enricher step does not support: "
                "structured_outputs, reasoning.",
                id="no_structured_outputs",
            ),
            pytest.param(
                LLMSettings(MODEL="openai/gpt-4o-mini", REASONING_EFFORT=ReasoningEffort.NONE),
                "openai/gpt-4o-mini",
                "OpenRouter model 'openai/gpt-4o-mini' for the enricher step does not support: reasoning.",
                id="no_reasoning",
            ),
            pytest.param(
                LLMSettings(MODEL="mistralai/mistral-small", REASONING_EFFORT=ReasoningEffort.HIGH, MAX_TOKENS=1000),
                "mistralai/mistral-small",
                "OpenRouter model 'mistralai/mistral-small' for the enricher step does not support: max_tokens.",
                id="missing_step_parameters",
            ),
            pytest.param(
                LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.MINIMAL),
                "google/gemini-2.5-flash",
                "OpenRouter model 'google/gemini-2.5-flash' for the enricher step does not support the 'minimal' "
                "reasoning effort (supported: high, medium, low).",
                id="unsupported_effort",
            ),
            pytest.param(
                LLMSettings(
                    MODEL="openai/gpt-5-mini",
                    REASONING_EFFORT=ReasoningEffort.MINIMAL,
                    FALLBACK_MODELS=["google/gemini-2.5-flash"],
                ),
                "google/gemini-2.5-flash",
                "OpenRouter model 'google/gemini-2.5-flash' for the enricher step does not support the 'minimal' "
                "reasoning effort (supported: high, medium, low).",
                id="fallback_unsupported_effort",
            ),
        ],
    )
    async def test__check_models__invalid(
        self,
        client: OpenRouterClient,
        llm: LLMSettings,
        expected_model: str,
        expected_message: str,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=MODELS_URL, method="GET", json=CATALOG)

        with pytest.raises(LLMModelError) as exc_info:
            await client.check_models({"enricher": llm})

        assert str(exc_info.value) == expected_message
        assert exc_info.value.step == "enricher"
        assert exc_info.value.model == expected_model

    @pytest.mark.parametrize(
        ("exception", "expected"),
        [
            pytest.param(LLMRateLimitError(), False, id="rate_limit_exhausted"),
            pytest.param(RateLimitRetry(delay=1), True, id="rate_limit_retry"),
            pytest.param(httpx.ConnectError("boom"), True, id="network"),
            pytest.param(ValueError(), False, id="other"),
        ],
    )
    def test__is_retryable_error(self, exception: BaseException, expected: bool) -> None:
        assert _is_retryable_error(exception) is expected

    @pytest.mark.parametrize(
        ("status_code", "expected"),
        [
            pytest.param(codes.BAD_REQUEST, False, id="400"),
            pytest.param(codes.REQUEST_TIMEOUT, True, id="408"),
            pytest.param(codes.TOO_MANY_REQUESTS, True, id="429"),
            pytest.param(codes.INTERNAL_SERVER_ERROR, True, id="500"),
            pytest.param(codes.SERVICE_UNAVAILABLE, False, id="503"),
        ],
    )
    def test__is_retryable_error__http_status(self, status_code: int, expected: bool) -> None:
        response = httpx.Response(status_code, request=httpx.Request("POST", URL))
        exception = httpx.HTTPStatusError("error", request=response.request, response=response)

        assert _is_retryable_error(exception) is expected
