import asyncio
import json
import logging
from collections.abc import Iterator
from datetime import UTC
from datetime import datetime
from typing import Any
from unittest import mock

import httpx

import pytest
from pytest_httpx import HTTPXMock

from museflow.application.inputs.taste import BuildTasteProfileConfigInput
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepResumed
from museflow.application.outputs.progress import StepStarted
from museflow.application.ports.profiler import TasteProfilerPort
from museflow.application.use_cases.taste_profile_build import BuildTasteProfileUseCase
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import Locale
from museflow.domain.enums import ProgressStep
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.exceptions import TasteProfileBuildError
from museflow.domain.exceptions import TasteProfileBuildInProgressError
from museflow.domain.exceptions import TasteProfileBuildPausedError
from museflow.domain.exceptions import TasteProfileNoSeedError
from museflow.domain.exceptions import TasteProfileRatedOnlyMismatchError
from museflow.domain.exceptions import TasteProfilerRateLimitExceededError
from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.domain.value_objects.taste import TasteProfileCheckpoint
from museflow.domain.value_objects.taste import TasteProfileData
from museflow.infrastructure.adapters.profilers.openrouter.client import OpenRouterTasteProfileAdapter
from museflow.infrastructure.adapters.profilers.openrouter.schemas import split_weights

from tests.integration.factories.models.taste import TasteProfileDataFactory
from tests.unit.factories.entities.taste import TasteProfileFactory
from tests.unit.factories.inputs.taste import BuildTasteProfileConfigInputFactory
from tests.unit.factories.value_objects.llm import LLMUsageFactory
from tests.unit.factories.value_objects.taste import ListeningPeriodFactory
from tests.unit.factories.value_objects.taste import PeriodTrackFactory

URL = "https://openrouter.ai/api/v1/chat/completions"


class TestBuildTasteProfileUseCase:
    @pytest.fixture
    def profile_data(self) -> TasteProfileData:
        return TasteProfileDataFactory.build(
            personality_archetype=None,
            life_phase_insights=[],
            # Use valid GenreTag / MoodTag values so the adapter filter is a no-op
            core_identity={"indie-rock": 0.8, "electronic": 0.4},
            current_vibe={"hip-hop": 0.6},
            taste_timeline=[
                {
                    "era_label": "Test Era",
                    "started_on": "2020-01-01",
                    "ended_on": "2021-12-31",
                    "technical_fingerprint": {
                        "energy": 0.7,
                        "acousticness": 0.6,
                        "rhythmic_complexity": 0.4,
                        "atmospheric": 0.5,
                        "instrumentalness": 0.2,
                    },
                    "dominant_moods": ["melancholic"],
                    "periods": 1,
                }
            ],
        )

    @pytest.fixture
    def completion(self, profile_data: TasteProfileData) -> dict[str, Any]:
        serializable = {
            **profile_data,
            "core_identity": split_weights(profile_data["core_identity"]),
            "current_vibe": split_weights(profile_data["current_vibe"]),
            # One reply serves every step: the merge reads its decision, the other steps ignore it
            "absorb": False,
        }

        return {
            "choices": [
                {
                    "message": {"role": "assistant", "content": json.dumps(serializable)},
                    "finish_reason": "stop",
                }
            ]
        }

    @pytest.fixture
    def config(self) -> BuildTasteProfileConfigInput:
        return BuildTasteProfileConfigInputFactory.build(
            throttling_sleep_seconds=0.0,
        )

    @pytest.fixture
    def periods(
        self, request: pytest.FixtureRequest, mock_track_play_repository: mock.AsyncMock
    ) -> list[ListeningPeriod]:
        """`request.param` listening periods of 3 tracks each, as the plays repository returns them."""
        # The dates of the era in `profile_data`, which the code takes from its period
        periods = ListeningPeriodFactory.batch(
            request.param, start=datetime(2020, 1, 1, tzinfo=UTC), end=datetime(2021, 12, 31, tzinfo=UTC)
        )
        mock_track_play_repository.count_played_tracks.return_value = 3 * request.param
        mock_track_play_repository.get_periods.return_value = periods
        return periods

    @pytest.fixture
    def use_case(
        self,
        mock_uow: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        mock_progress: mock.AsyncMock,
    ) -> BuildTasteProfileUseCase:
        return BuildTasteProfileUseCase(
            profiler=openrouter_profiler,
            uow=mock_uow,
            progress=mock_progress,
        )

    @pytest.fixture
    def mock_sleep(self) -> Iterator[mock.AsyncMock]:
        with mock.patch(
            "museflow.application.use_cases.taste_profile_build.asyncio.sleep",
            new_callable=mock.AsyncMock,
        ) as mocked:
            yield mocked

    @pytest.fixture
    def mock_segment(
        self,
        request: pytest.FixtureRequest,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
    ) -> Iterator[mock.AsyncMock]:
        with mock.patch.object(
            openrouter_profiler,
            "build_profile_segment",
            new_callable=mock.AsyncMock,
            return_value=profile_data,
            side_effect=getattr(request, "param", None),
        ) as mocked:
            yield mocked

    @pytest.fixture
    def mock_merge(
        self,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
    ) -> Iterator[mock.AsyncMock]:
        with mock.patch.object(
            openrouter_profiler,
            "merge_profiles",
            new_callable=mock.AsyncMock,
            return_value=profile_data,
        ) as mocked:
            yield mocked

    @pytest.fixture
    def mock_reflect(
        self,
        request: pytest.FixtureRequest,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
    ) -> Iterator[mock.AsyncMock]:
        with mock.patch.object(
            openrouter_profiler,
            "reflect_on_profile",
            new_callable=mock.AsyncMock,
            side_effect=request.param,
        ) as mocked:
            yield mocked

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__nominal__multiple_batches(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        # 3 build_profile_segment + 2 merge_profiles + 1 reflect_on_profile
        for _ in range(6):
            httpx_mock.add_response(
                url=URL,
                method="POST",
                json=completion,
            )

        expected_profile = TasteProfileFactory.build(user_id=user.id)
        mock_taste_profile_repository.upsert.return_value = expected_profile

        profile = await use_case.build_profile(user=user, config=config)

        assert profile is expected_profile
        mock_taste_profile_repository.upsert.assert_called_once()
        # The reflection keeps the code's timeline: no absorb, so one era per period
        assert mock_taste_profile_repository.upsert.call_args.args[0].profile == {
            **profile_data,
            "taste_timeline": profile_data["taste_timeline"] * 3,
        }
        assert mock_taste_profile_repository.upsert.call_args.args[0].rated_only is config.rated_only
        # The periods are saved once, with the first checkpoint
        assert [call.kwargs["periods"] for call in mock_taste_profile_repository.upsert_checkpoint.call_args_list] == [
            periods,
            None,
            None,
        ]

    @pytest.mark.parametrize(
        ("played_tracks", "expected_periods"),
        [
            # A small library: periods of 200 played tracks at least
            (450, 3),
            # A large one: the cap on the periods
            (10_000, 20),
        ],
    )
    @pytest.mark.parametrize("user", [{"locale": Locale.FR}], indirect=True)
    @pytest.mark.parametrize("mock_reflect", [None], indirect=True)
    async def test__periods__sized_from_played_tracks__merge_weighted_by_plays(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        profile_data: TasteProfileData,
        mock_track_play_repository: mock.AsyncMock,
        mock_segment: mock.AsyncMock,
        mock_merge: mock.AsyncMock,
        mock_reflect: mock.AsyncMock,
        played_tracks: int,
        expected_periods: int,
    ) -> None:
        mock_track_play_repository.count_played_tracks.return_value = played_tracks
        periods = [ListeningPeriodFactory.build(plays=plays) for plays in (100, 300, 600)]
        mock_track_play_repository.get_periods.return_value = periods
        mock_reflect.side_effect = None
        mock_reflect.return_value = profile_data

        await use_case.build_profile(user=user, config=config)

        mock_track_play_repository.get_periods.assert_awaited_once_with(
            user_id=user.id, periods=expected_periods, tracks_per_period=2000, min_score=None
        )
        assert [call.args for call in mock_segment.call_args_list] == [(period, Locale.FR) for period in periods]
        # Each period weighs its share of the plays processed so far
        assert [call.args[2:] for call in mock_merge.call_args_list] == [
            (300 / 400, Locale.FR),
            (600 / 1000, Locale.FR),
        ]

    @pytest.mark.parametrize("mock_reflect", [None], indirect=True)
    async def test__seeds__part_of_plays(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        profile_data: TasteProfileData,
        mock_taste_profile_repository: mock.AsyncMock,
        mock_track_play_repository: mock.AsyncMock,
        mock_segment: mock.AsyncMock,
        mock_merge: mock.AsyncMock,
        mock_reflect: mock.AsyncMock,
    ) -> None:
        # A period past the bound of its tracks, too large to build in an integration test: 3 of its plays left out
        periods = [
            ListeningPeriodFactory.build(plays=6, tracks=PeriodTrackFactory.batch(size=2, plays=3)),
            ListeningPeriodFactory.build(plays=10, tracks=PeriodTrackFactory.batch(size=1, plays=7)),
        ]
        mock_track_play_repository.count_played_tracks.return_value = 3
        mock_track_play_repository.get_periods.return_value = periods
        mock_reflect.side_effect = None
        mock_reflect.return_value = profile_data

        await use_case.build_profile(user=user, config=config)

        taste_profile = mock_taste_profile_repository.upsert.call_args.args[0]
        assert taste_profile.profiler_metadata["seeds"] == {"periods": 2, "plays_covered": 0.812}

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__profiler_calls__run_outside_any_block(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        periods: list[ListeningPeriod],
        mock_uow: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        blocks_open: list[bool] = []

        def respond(request: httpx.Request) -> httpx.Response:
            blocks_open.append(mock_uow.block_open)
            return httpx.Response(200, json=completion)

        httpx_mock.add_callback(
            respond,
            url=URL,
            method="POST",
            is_reusable=True,
        )
        config = BuildTasteProfileConfigInputFactory.build(
            throttling_sleep_seconds=0.0,
            resume=False,
        )

        await use_case.build_profile(user=user, config=config)

        # 3 segments + 2 merges + 1 reflection
        assert blocks_open == [False] * 6
        # The lease claimed, the played tracks counted and the periods read, one checkpoint per period, the final
        # upsert with the LLM usage, then the lease released: every cost was saved with its step, none is left for
        # the end
        assert mock_uow.__aenter__.await_count == 7

    @pytest.mark.parametrize("periods", [1], indirect=True)
    async def test__nominal__single_batch(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        # 1 period → 1 build_profile_segment + 1 reflect_on_profile (no merge)
        for _ in range(2):
            httpx_mock.add_response(
                url=URL,
                method="POST",
                json=completion,
            )

        mock_taste_profile_repository.upsert.return_value = TasteProfileFactory.build(user_id=user.id)

        profile = await use_case.build_profile(user=user, config=config)

        assert profile is not None
        assert profile.user_id == user.id
        assert mock_taste_profile_repository.upsert.call_args.args[0].profile == profile_data

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__throttling(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
        mock_sleep: mock.AsyncMock,
    ) -> None:
        # 3 periods: sleep called twice (between periods 1→2 and 2→3, not after the last)
        config = BuildTasteProfileConfigInputFactory.build(
            throttling_sleep_seconds=1.0,
        )

        for _ in range(6):
            httpx_mock.add_response(
                url=URL,
                method="POST",
                json=completion,
            )

        mock_taste_profile_repository.upsert.return_value = TasteProfileFactory.build(user_id=user.id)

        await use_case.build_profile(user=user, config=config)

        assert mock_sleep.call_count == 2
        mock_sleep.assert_called_with(1.0)

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__no_throttling(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
        mock_sleep: mock.AsyncMock,
    ) -> None:
        # throttling_sleep_seconds=0.0 (default from factory) — sleep never called

        for _ in range(6):
            httpx_mock.add_response(
                url=URL,
                method="POST",
                json=completion,
            )

        mock_taste_profile_repository.upsert.return_value = TasteProfileFactory.build(user_id=user.id)

        await use_case.build_profile(user=user, config=config)

        mock_sleep.assert_not_called()

    async def test__no_seed(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        mock_track_play_repository: mock.AsyncMock,
    ) -> None:
        mock_track_play_repository.count_played_tracks.return_value = 0

        with pytest.raises(TasteProfileNoSeedError):
            await use_case.build_profile(user=user, config=config)

        mock_track_play_repository.get_periods.assert_not_called()

    async def test__rated_only__counts_the_rated_tracks_only(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        mock_track_play_repository: mock.AsyncMock,
    ) -> None:
        mock_track_play_repository.count_played_tracks.return_value = 0
        config = BuildTasteProfileConfigInputFactory.build(rated_only=True)

        with pytest.raises(TasteProfileNoSeedError):
            await use_case.build_profile(user=user, config=config)

        mock_track_play_repository.count_played_tracks.assert_awaited_once_with(user_id=user.id, min_score=0)

    async def test__resume__checkpoint_found(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        mock_taste_profile_repository: mock.AsyncMock,
        mock_track_play_repository: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
        mock_progress: mock.AsyncMock,
    ) -> None:
        # Checkpoint at batch 1 — only batches 2 and 3 are processed (2 segment + 2 merge + 1 reflect = 5 calls)
        config = BuildTasteProfileConfigInputFactory.build(resume=True)
        mock_taste_profile_repository.get.return_value = TasteProfileFactory.build(
            user_id=user.id, name=config.name, status=TasteProfileStatus.BUILDING, rated_only=config.rated_only
        )
        mock_taste_profile_repository.get_checkpoint.return_value = TasteProfileCheckpoint(
            profile=profile_data, batch_index=1, periods=ListeningPeriodFactory.batch(size=3)
        )
        mock_taste_profile_repository.upsert.return_value = TasteProfileFactory.build(user_id=user.id)

        for _ in range(5):
            httpx_mock.add_response(
                url=URL,
                method="POST",
                json=completion,
            )

        await use_case.build_profile(user=user, config=config)

        mock_taste_profile_repository.get_checkpoint.assert_called_once_with(user.id, config.name)
        # The periods of the first try, not cut again
        mock_track_play_repository.count_played_tracks.assert_not_awaited()
        mock_track_play_repository.get_periods.assert_not_awaited()
        assert [call.kwargs["periods"] for call in mock_taste_profile_repository.upsert_checkpoint.call_args_list] == [
            None,
            None,
        ]
        # The progress starts at the checkpoint
        assert [call.args[0] for call in mock_progress.publish.await_args_list] == [
            StepStarted(step=ProgressStep.TASTE_PERIODS, total=3),
            StepResumed(step=ProgressStep.TASTE_PERIODS, done=1, total=3),
            StepAdvanced(step=ProgressStep.TASTE_PERIODS, done=2, total=3),
            StepAdvanced(step=ProgressStep.TASTE_PERIODS, done=3, total=3),
            StepDone(step=ProgressStep.TASTE_PERIODS),
            StepStarted(step=ProgressStep.TASTE_REFLECT),
            StepDone(step=ProgressStep.TASTE_REFLECT),
        ]

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__resume__no_checkpoint(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        profile_data: TasteProfileData,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        config = BuildTasteProfileConfigInputFactory.build(resume=True)
        mock_taste_profile_repository.get.return_value = None
        mock_taste_profile_repository.get_checkpoint.return_value = None
        mock_taste_profile_repository.upsert.return_value = TasteProfileFactory.build(user_id=user.id)

        for _ in range(6):
            httpx_mock.add_response(
                url=URL,
                method="POST",
                json=completion,
            )

        await use_case.build_profile(user=user, config=config)

        mock_taste_profile_repository.get_checkpoint.assert_called_once_with(user.id, config.name)

    async def test__resume__rated_only_mismatch(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        mock_taste_profile_repository: mock.AsyncMock,
        mock_taste_build_repository: mock.AsyncMock,
    ) -> None:
        config = BuildTasteProfileConfigInputFactory.build(resume=True, rated_only=True)
        mock_taste_profile_repository.get.return_value = TasteProfileFactory.build(
            user_id=user.id, name=config.name, status=TasteProfileStatus.BUILDING, rated_only=False
        )

        with pytest.raises(TasteProfileRatedOnlyMismatchError, match="rated_only=False"):
            await use_case.build_profile(user=user, config=config)

        mock_taste_build_repository.claim.assert_not_awaited()

    @pytest.mark.parametrize("periods", [3], indirect=True)
    @pytest.mark.parametrize(
        ("mock_segment", "reason"),
        [
            pytest.param(TasteProfilerRateLimitExceededError("rate limit"), "rate limit", id="rate_limit_exceeded"),
            pytest.param(TasteProfileBuildError("bad response"), "bad response", id="build_exception"),
        ],
        indirect=["mock_segment"],
    )
    async def test__batch_fail__pauses(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        mock_segment: mock.AsyncMock,
        reason: str,
    ) -> None:
        # Batch 1 fails: the build pauses at once, no checkpoint saved

        with pytest.raises(TasteProfileBuildPausedError) as exc_info:
            await use_case.build_profile(user=user, config=config)

        assert exc_info.value.batch_index == 1
        assert exc_info.value.total_batches == 3
        assert exc_info.value.reason == reason
        mock_taste_profile_repository.upsert_checkpoint.assert_not_called()
        mock_taste_profile_repository.upsert.assert_not_called()

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__paused__usage_recorded(
        self,
        user: User,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_uow: mock.AsyncMock,
        mock_taste_profile_repository: mock.AsyncMock,
        mock_llm_usage_repository: mock.AsyncMock,
        mock_progress: mock.AsyncMock,
    ) -> None:
        usage = LLMUsageFactory.build()
        profiler = mock.AsyncMock(spec=TasteProfilerPort, **{"pop_usages.return_value": [usage]})
        profiler.build_profile_segment.side_effect = TasteProfileBuildError("bad response")

        with pytest.raises(TasteProfileBuildPausedError):
            await BuildTasteProfileUseCase(uow=mock_uow, profiler=profiler, progress=mock_progress).build_profile(
                user=user, config=config
            )

        mock_taste_profile_repository.get.assert_awaited_once_with(user_id=user.id, name=config.name)
        (record,) = mock_llm_usage_repository.bulk_accumulate.call_args.args[0]
        assert (record.operation, record.usage) == (LLMOperation.TASTE_BUILD, usage)

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__batch_fail__pauses__checkpoint_preserved(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        profile_data: TasteProfileData,
        mock_taste_profile_repository: mock.AsyncMock,
        mock_segment: mock.AsyncMock,
    ) -> None:
        # Batch 1 succeeds (checkpoint saved), batch 2 fails: pauses at 2/3, upsert never called
        mock_segment.side_effect = [profile_data, TasteProfilerRateLimitExceededError("rate limit")]

        with pytest.raises(TasteProfileBuildPausedError) as exc_info:
            await use_case.build_profile(user=user, config=config)

        assert exc_info.value.batch_index == 2
        assert exc_info.value.total_batches == 3
        assert exc_info.value.reason == "rate limit"
        mock_taste_profile_repository.upsert_checkpoint.assert_called_once()
        mock_taste_profile_repository.upsert.assert_not_called()

    @pytest.mark.parametrize("periods", [3], indirect=True)
    @pytest.mark.parametrize(
        ("mock_reflect", "reason"),
        [
            (TasteProfilerRateLimitExceededError("rate limit"), "rate limit"),
            (TasteProfileBuildError("bad response"), "bad response"),
        ],
        indirect=["mock_reflect"],
    )
    async def test__reflect_fail__pauses_after_last_checkpoint(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        mock_segment: mock.AsyncMock,
        mock_merge: mock.AsyncMock,
        mock_reflect: mock.AsyncMock,
        reason: str,
    ) -> None:

        with pytest.raises(TasteProfileBuildPausedError) as exc_info:
            await use_case.build_profile(user=user, config=config)

        assert exc_info.value.batch_index == 3
        assert exc_info.value.total_batches == 3
        assert exc_info.value.reason == reason
        assert mock_taste_profile_repository.upsert_checkpoint.call_count == 3
        mock_taste_profile_repository.upsert.assert_not_called()

    @pytest.mark.parametrize("user", [{"locale": Locale.FR}], indirect=True)
    @pytest.mark.parametrize("periods", [3], indirect=True)
    @pytest.mark.parametrize("mock_reflect", [None], indirect=True)
    async def test__resume__checkpoint_at_last_batch__only_reflects(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        periods: list[ListeningPeriod],
        profile_data: TasteProfileData,
        mock_taste_profile_repository: mock.AsyncMock,
        mock_segment: mock.AsyncMock,
        mock_merge: mock.AsyncMock,
        mock_reflect: mock.AsyncMock,
    ) -> None:
        config = BuildTasteProfileConfigInputFactory.build(resume=True)
        mock_taste_profile_repository.get.return_value = None
        mock_taste_profile_repository.get_checkpoint.return_value = TasteProfileCheckpoint(
            profile=profile_data, batch_index=3, periods=periods
        )
        mock_taste_profile_repository.upsert.return_value = TasteProfileFactory.build(user_id=user.id)
        mock_reflect.side_effect = None
        mock_reflect.return_value = profile_data

        await use_case.build_profile(user=user, config=config)

        mock_segment.assert_not_called()
        mock_merge.assert_not_called()
        mock_reflect.assert_awaited_once_with(profile_data, Locale.FR)
        mock_taste_profile_repository.upsert_checkpoint.assert_not_called()
        mock_taste_profile_repository.upsert.assert_called_once()

    @pytest.mark.parametrize("periods", [3], indirect=True)
    async def test__lease__taken_over__stops_before_writing(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        mock_taste_build_repository: mock.AsyncMock,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)
        mock_taste_build_repository.renew.return_value = False

        with pytest.raises(TasteProfileBuildInProgressError, match="took taste profile"):
            await use_case.build_profile(user=user, config=config)

        # The first period's checkpoint is not written over the build that took the profile over.
        mock_taste_profile_repository.upsert_checkpoint.assert_not_awaited()
        build_id = mock_taste_build_repository.claim.await_args.kwargs["build_id"]
        assert mock_taste_build_repository.renew.await_args.kwargs["build_id"] == build_id
        mock_taste_build_repository.release.assert_awaited_once_with(
            user_id=user.id, name=config.name, build_id=build_id
        )

    async def test__lease__released_on_cancel(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        mock_track_play_repository: mock.AsyncMock,
        mock_taste_build_repository: mock.AsyncMock,
    ) -> None:
        # Ctrl-C cancels the task: the lease must be released, so that --resume can run at once.
        mock_track_play_repository.count_played_tracks.side_effect = asyncio.CancelledError()

        with pytest.raises(asyncio.CancelledError):
            await use_case.build_profile(user=user, config=config)

        build_id = mock_taste_build_repository.claim.await_args.kwargs["build_id"]
        mock_taste_build_repository.release.assert_awaited_once_with(
            user_id=user.id, name=config.name, build_id=build_id
        )

    @pytest.mark.parametrize("periods", [1], indirect=True)
    async def test__lease__release_fails__logged(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        periods: list[ListeningPeriod],
        mock_taste_profile_repository: mock.AsyncMock,
        mock_taste_build_repository: mock.AsyncMock,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion, is_reusable=True)
        mock_taste_build_repository.release.side_effect = Exception("Boom")

        with caplog.at_level(logging.WARNING):
            profile = await use_case.build_profile(user=user, config=config)

        # The build's outcome is kept: the lease expires on its own.
        assert profile == mock_taste_profile_repository.upsert.return_value
        assert [record.getMessage() for record in caplog.records] == [
            f"Failed to release the lease of taste profile '{config.name}', it expires on its own"
        ]
