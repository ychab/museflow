import json
from typing import Any

from httpx import codes

import pytest
from pytest_httpx import HTTPXMock

from museflow.domain.const import TASTE_ERA_MAX_PERIODS
from museflow.domain.const import TASTE_TIMELINE_MAX_ERAS
from museflow.domain.enums import Locale
from museflow.domain.exceptions import TasteProfileBuildError
from museflow.domain.exceptions import TasteProfilerRateLimitExceededError
from museflow.domain.value_objects.taste import TasteProfileData
from museflow.infrastructure.adapters.profilers.openrouter.client import OpenRouterTasteProfileAdapter
from museflow.infrastructure.adapters.profilers.openrouter.client import _format_tracks
from museflow.infrastructure.adapters.profilers.openrouter.schemas import split_weights

from tests.integration.factories.models.taste import TasteProfileDataFactory
from tests.unit.factories.entities.taste import TasteEraFactory
from tests.unit.factories.entities.track import UserTrackFactory
from tests.unit.factories.value_objects.taste import ListeningPeriodFactory
from tests.unit.factories.value_objects.taste import PeriodTrackFactory

URL = "https://openrouter.ai/api/v1/chat/completions"


class TestOpenRouterTasteProfileAdapter:
    @pytest.fixture
    def profile_data(self) -> TasteProfileData:
        return TasteProfileDataFactory.build(
            personality_archetype=None,
            life_phase_insights=[],
            core_identity={"indie-rock": 0.8, "melancholic": 0.4},  # valid tags, kept by the adapter filter
            current_vibe={"hip-hop": 0.6},
        )

    @pytest.fixture
    def completion(self, profile_data: TasteProfileData) -> dict[str, Any]:
        content = {
            **profile_data,
            "core_identity": split_weights(profile_data["core_identity"]),
            "current_vibe": split_weights(profile_data["current_vibe"]),
            "behavioral_traits": None,
        }
        return {
            "model": "google/gemini-2.5-flash-lite",
            "choices": [{"message": {"role": "assistant", "content": json.dumps(content)}, "finish_reason": "stop"}],
        }

    def test__display_name(self, openrouter_profiler: OpenRouterTasteProfileAdapter) -> None:
        assert openrouter_profiler.display_name == "OpenRouter"

    def test__profiler_metadata(self, openrouter_profiler: OpenRouterTasteProfileAdapter) -> None:
        metadata = openrouter_profiler.profiler_metadata

        assert metadata["gateway"] == "openrouter"
        assert metadata["steps"]["segment"] == {
            "model": "google/gemini-2.5-flash-lite",
            "fallback_models": [],
            "reasoning_effort": "low",
            "max_tokens": None,
            "temperature": None,
        }
        assert metadata["steps"]["merge"]["model"] == "google/gemini-2.5-flash"
        assert metadata["steps"]["reflect"]["model"] == "google/gemini-2.5-pro"
        assert metadata["steps"]["reflect"]["reasoning_effort"] == "high"
        json.dumps(metadata)  # stored as JSONB

    async def test__build_profile_segment__null_traits(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        completion: dict[str, Any],
        profile_data: TasteProfileData,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        profile = await openrouter_profiler.build_profile_segment(ListeningPeriodFactory.build(), Locale.FR)

        assert profile["behavioral_traits"] == {}
        assert profile["core_identity"] == profile_data["core_identity"]
        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["model"] == "google/gemini-2.5-flash-lite"
        assert body["response_format"]["json_schema"]["name"] == "TasteProfileResponse"
        assert [message["role"] for message in body["messages"]] == ["user"]
        assert "free text value of the JSON in French" in body["messages"][0]["content"]

    async def test__merge_profiles__merge_model(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
        httpx_mock: HTTPXMock,
    ) -> None:
        foundation = TasteProfileDataFactory.build(
            taste_timeline=[
                TasteEraFactory.build(era_label="Early Days", started_on="2020-01-01", ended_on="2020-12-31"),
                TasteEraFactory.build(era_label="Late-Night Indie", started_on="2021-01-01", ended_on="2021-06-30"),
            ]
        )
        segment = TasteProfileDataFactory.build(
            taste_timeline=[
                TasteEraFactory.build(era_label="More Indie", started_on="2021-07-01", ended_on="2021-12-31")
            ]
        )
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={"choices": [{"message": {"content": '{"absorb": true, "oldest_label": null}'}}]},
        )

        profile = await openrouter_profiler.merge_profiles(foundation, segment, 0.3, Locale.FR)

        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["model"] == "google/gemini-2.5-flash"
        assert body["reasoning"] == {"effort": "low"}
        prompt = body["messages"][0]["content"]
        assert "Late-Night Indie" in prompt
        assert "More Indie" in prompt
        assert "Early Days" not in prompt  # only the last era is compared while the timeline has room
        assert '- "oldest_label": null' in prompt
        assert "free text value of the JSON in French" in prompt
        assert [(era["era_label"], era["started_on"], era["ended_on"]) for era in profile["taste_timeline"]] == [
            ("Early Days", "2020-01-01", "2020-12-31"),
            ("Late-Night Indie", "2021-01-01", "2021-12-31"),
        ]

    async def test__merge_profiles__timeline_full(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        eras = [TasteEraFactory.build(era_label=f"Era {i}") for i in range(TASTE_TIMELINE_MAX_ERAS)]
        foundation = TasteProfileDataFactory.build(taste_timeline=eras)
        segment = TasteProfileDataFactory.build(taste_timeline=[TasteEraFactory.build(era_label="New Era")])
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={"choices": [{"message": {"content": '{"absorb": false, "oldest_label": "Formative Years"}'}}]},
        )

        profile = await openrouter_profiler.merge_profiles(foundation, segment, 0.3, Locale.EN)

        prompt = json.loads(httpx_mock.get_requests()[0].content)["messages"][0]["content"]
        assert "Era 0" in prompt
        assert "Era 1" in prompt
        assert "Name the era covering both" in prompt
        labels = [era["era_label"] for era in profile["taste_timeline"]]
        assert len(labels) == TASTE_TIMELINE_MAX_ERAS
        assert labels[0] == "Formative Years"
        assert labels[-1] == "New Era"

    async def test__merge_profiles__era_full__no_call(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        foundation = TasteProfileDataFactory.build(
            taste_timeline=[TasteEraFactory.build(era_label="Late-Night Indie", periods=TASTE_ERA_MAX_PERIODS)]
        )
        segment = TasteProfileDataFactory.build(taste_timeline=[TasteEraFactory.build(era_label="More Indie")])

        profile = await openrouter_profiler.merge_profiles(foundation, segment, 0.3, Locale.EN)

        assert not httpx_mock.get_requests()
        assert [era["era_label"] for era in profile["taste_timeline"]] == ["Late-Night Indie", "More Indie"]

    async def test__merge_profiles__empty_foundation_timeline__no_call(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        foundation = TasteProfileDataFactory.build(taste_timeline=[])
        segment = TasteProfileDataFactory.build(taste_timeline=[TasteEraFactory.build()])

        profile = await openrouter_profiler.merge_profiles(foundation, segment, 0.3, Locale.EN)

        assert not httpx_mock.get_requests()
        assert profile["taste_timeline"] == segment["taste_timeline"]

    async def test__reflect_on_profile__reflect_model(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        completion: dict[str, Any],
        profile_data: TasteProfileData,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        await openrouter_profiler.reflect_on_profile(profile_data, Locale.FR)

        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["model"] == "google/gemini-2.5-pro"
        assert body["reasoning"] == {"effort": "high"}
        prompt = body["messages"][0]["content"]
        assert '"mood": [{"key": "melancholic", "value": 0.4}]' in prompt
        assert "free text value of the JSON in French" in prompt

    async def test__rate_limit__raises_rate_limit_exceeded(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.TOO_MANY_REQUESTS,
            headers={"Retry-After": "6"},  # above max_retry_wait=5
        )

        with pytest.raises(TasteProfilerRateLimitExceededError, match="exceeds max wait"):
            await openrouter_profiler.build_profile_segment(ListeningPeriodFactory.build(), Locale.EN)

    async def test__request_rejected__raises_build_exception(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.PAYMENT_REQUIRED,
            json={"error": {"code": 402, "message": "Insufficient credits"}},
        )

        with pytest.raises(TasteProfileBuildError, match="Insufficient credits"):
            await openrouter_profiler.build_profile_segment(ListeningPeriodFactory.build(), Locale.EN)

    async def test__invalid_response__raises_build_exception(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={"choices": [{"message": {"content": '{"wrong_key": "bad"}'}, "finish_reason": "stop"}]},
            is_reusable=True,
        )

        with pytest.raises(TasteProfileBuildError, match="Invalid taste profile response"):
            await openrouter_profiler.build_profile_segment(ListeningPeriodFactory.build(), Locale.EN)

        assert len(httpx_mock.get_requests()) == 3  # initial call + 2 self-healing retries


class TestFormatTracks:
    def test__unrated_track__no_score_field(self) -> None:
        period_track = PeriodTrackFactory.build(user_track=UserTrackFactory.build(score=None))
        assert "score:" not in _format_tracks([period_track])

    def test__score_zero__shown(self) -> None:
        period_track = PeriodTrackFactory.build(user_track=UserTrackFactory.build(score=0))
        assert "score:0" in _format_tracks([period_track])

    def test__period_plays__shown_not_total(self) -> None:
        period_track = PeriodTrackFactory.build(plays=7, user_track=UserTrackFactory.build(score=8, played_count=40))
        assert _format_tracks([period_track]).startswith("plays:7 | score:8 | ")
