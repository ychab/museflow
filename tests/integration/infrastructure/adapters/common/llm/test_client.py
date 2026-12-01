import logging
import os
from collections.abc import AsyncGenerator
from typing import Any
from typing import Final
from unittest import mock

from httpx import codes

from pydantic import BaseModel
from pydantic import HttpUrl

import pytest
from tenacity import stop_after_attempt

from museflow.domain.enums import ReasoningEffort
from museflow.infrastructure.adapters.common.llm.client import OpenRouterClient
from museflow.infrastructure.adapters.common.llm.exceptions import LLMCreditsExhaustedError
from museflow.infrastructure.adapters.common.llm.exceptions import LLMRequestError
from museflow.infrastructure.adapters.common.llm.json_schema import JsonSchemaProperty
from museflow.infrastructure.adapters.common.llm.schemas import ChatMessage
from museflow.infrastructure.config.settings.openrouter import LLMSettings

from tests.integration.utils.wiremock import WireMockContext

# The shape of OpenRouter's budget errors, as its documentation shows them (fictional amounts)
IN_FLIGHT_BUDGET_ERROR: Final[dict[str, Any]] = {
    "error": {
        "code": 402,
        "message": "This request would exceed your available credits with the requests in flight.",
        "metadata": {
            "reason": "in_flight_budget_exhausted",
            "limit_source": "openrouter_in_flight_budget",
            "remedy_hint": "Retry once the requests in flight settle, or add credits.",
        },
    }
}


class Answer(BaseModel):
    value: int


def _budget_error(code: int, limit_source: str) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": "Budget limit exceeded. $30.00 of $30.00 used.",
            "metadata": {"limit_source": limit_source, "remedy_hint": "Raise the limit or add credits."},
        }
    }


@pytest.mark.wiremock("openrouter")
class TestOpenRouterClient:
    @pytest.fixture
    async def openrouter_client(self, monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[OpenRouterClient]:
        monkeypatch.setattr(OpenRouterClient.make_api_call.retry, "stop", stop_after_attempt(1))

        async with OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl(os.environ["WIREMOCK_OPENROUTER_BASE_URL"]),
            verify_ssl=False,
        ) as client:
            yield client

    async def test__complete__nominal(self, openrouter_client: OpenRouterClient) -> None:
        result = await openrouter_client.complete(
            [ChatMessage(role="user", content="Integration test of the OpenRouter client")],
            response_model=Answer,
            schema=JsonSchemaProperty.object({"value": JsonSchemaProperty.integer()}),
            llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
            adapter="test",
        )

        assert result == Answer(value=42)

    async def test__check_models__nominal(self, openrouter_client: OpenRouterClient) -> None:
        await openrouter_client.check_models(
            {"enricher": LLMSettings(MODEL="google/gemini-3.1-flash-lite", REASONING_EFFORT=ReasoningEffort.LOW)}
        )

    async def test__complete__in_flight_budget__waits_its_retry_after_once(
        self,
        openrouter_client: OpenRouterClient,
        openrouter_wiremock: WireMockContext,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(OpenRouterClient.make_api_call.retry, "stop", stop_after_attempt(2))
        tenacity_sleep = mock.AsyncMock(return_value=None)
        monkeypatch.setattr(OpenRouterClient.make_api_call.retry, "sleep", tenacity_sleep)
        openrouter_wiremock.create_mapping(
            method="POST",
            url_path="/chat/completions",
            status=codes.PAYMENT_REQUIRED,
            json_body=IN_FLIGHT_BUDGET_ERROR,
            headers={"Retry-After": "3"},
            scenario_name="in_flight_budget",
            required_state="Started",
            new_state="settled",
        )
        openrouter_wiremock.create_mapping(
            method="POST",
            url_path="/chat/completions",
            status=codes.OK,
            body_file_name="chat_completions_client.json",
            scenario_name="in_flight_budget",
            required_state="settled",
        )

        result = await openrouter_client.complete(
            [ChatMessage(role="user", content="prompt")],
            response_model=Answer,
            schema=JsonSchemaProperty.object({"value": JsonSchemaProperty.integer()}),
            llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
            adapter="test",
        )

        assert result == Answer(value=42)
        tenacity_sleep.assert_awaited_once_with(4)

    async def test__complete__in_flight_budget_without_retry_after__raises_request_error(
        self,
        openrouter_client: OpenRouterClient,
        openrouter_wiremock: WireMockContext,
    ) -> None:
        openrouter_wiremock.create_mapping(
            method="POST",
            url_path="/chat/completions",
            status=codes.PAYMENT_REQUIRED,
            json_body=IN_FLIGHT_BUDGET_ERROR,
        )

        with pytest.raises(LLMRequestError) as exc_info:
            await openrouter_client.complete(
                [ChatMessage(role="user", content="prompt")],
                response_model=Answer,
                schema=JsonSchemaProperty.object({"value": JsonSchemaProperty.integer()}),
                llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
                adapter="test",
            )

        assert not isinstance(exc_info.value, LLMCreditsExhaustedError)
        assert exc_info.value.status_code == codes.PAYMENT_REQUIRED

    @pytest.mark.parametrize(
        ("status", "limit_source"),
        [
            pytest.param(codes.PAYMENT_REQUIRED, "openrouter_key_limit", id="key_limit"),
            pytest.param(codes.PAYMENT_REQUIRED, "openrouter_credits", id="credits"),
            pytest.param(codes.FORBIDDEN, "openrouter_guardrail_budget", id="guardrail"),
        ],
    )
    async def test__complete__credits_spent__raises_credits_exhausted(
        self,
        openrouter_client: OpenRouterClient,
        openrouter_wiremock: WireMockContext,
        status: int,
        limit_source: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        openrouter_wiremock.create_mapping(
            method="POST",
            url_path="/chat/completions",
            status=status,
            json_body=_budget_error(status, limit_source),
        )

        with (
            caplog.at_level(logging.ERROR),
            pytest.raises(
                LLMCreditsExhaustedError, match=f"OpenRouter credits spent \\({limit_source}\\)"
            ) as exc_info,
        ):
            await openrouter_client.complete(
                [ChatMessage(role="user", content="prompt")],
                response_model=Answer,
                schema=JsonSchemaProperty.object({"value": JsonSchemaProperty.integer()}),
                llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
                adapter="test",
            )

        assert exc_info.value.status_code == status
        assert "$30.00 of $30.00 used" in str(exc_info.value)
        assert f"OpenRouter credits spent ({limit_source}) on test: top up the key or raise its cap" in caplog.text
