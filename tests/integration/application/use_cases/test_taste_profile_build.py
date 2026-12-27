import dataclasses
import io
import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.taste import BuildTasteProfileConfigInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.taste_profile_build import BuildTasteProfileUseCase
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import TasteProfileBuildInProgressError
from museflow.infrastructure.adapters.database.models.llm import LLMUsageModel
from museflow.infrastructure.adapters.database.models.taste import TasteProfileBuildModel
from museflow.infrastructure.adapters.database.models.taste import TasteProfileModel
from museflow.infrastructure.adapters.profilers.openrouter.client import OpenRouterTasteProfileAdapter
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter

from tests.integration.factories.models.taste import TasteProfileBuildModelFactory
from tests.integration.factories.models.track import TrackPlayModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.unit.factories.inputs.taste import BuildTasteProfileConfigInputFactory


@pytest.mark.wiremock("openrouter")
class TestBuildTasteProfileUseCase:
    @pytest.fixture
    def config(self) -> BuildTasteProfileConfigInput:
        return BuildTasteProfileConfigInputFactory.build(throttling_sleep_seconds=0.0)

    @pytest.fixture
    def use_case(
        self,
        uow: UnitOfWorkPort,
        openrouter_profiler: OpenRouterTasteProfileAdapter,
        progress: RichProgressAdapter,
    ) -> BuildTasteProfileUseCase:
        return BuildTasteProfileUseCase(
            profiler=openrouter_profiler,
            uow=uow,
            progress=progress,
        )

    async def test__nominal(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        async_session_db: AsyncSession,
        progress_output: io.StringIO,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # 201 played tracks make 2 periods of 102 plays: the replayed track seeds both, the never-played one none.
        replayed = await UserTrackModelFactory.create_async(user_id=user.id)
        await UserTrackModelFactory.create_async(user_id=user.id)

        for year in (2020, 2022):
            for day in (1, 2):
                await TrackPlayModelFactory.create_async(
                    user_track_id=replayed.id, played_at=datetime(year, 1, day, tzinfo=UTC)
                )

            await UserTrackModelFactory.create_batch_async(
                size=100, user_id=user.id, played_at_first=datetime(year, 1, 3, tzinfo=UTC)
            )

        with caplog.at_level(logging.INFO):
            profile = await use_case.build_profile(user=user, config=config)

        assert profile.tracks_count == 201
        assert f"Taste profile '{config.name}' seeded with 201 tracks in 2 periods, 100.0% of the plays" in caplog.text
        assert profile.profiler_metadata["seeds"] == {"periods": 2, "plays_covered": 1.0}
        output = progress_output.getvalue()
        assert "✓ Periods profiled    2 period(s)" in output
        assert "✓ Profile reflected" in output
        assert profile.user_id == user.id
        assert profile.logic_version == "v2.6"
        assert profile.profiler_metadata["gateway"] == "openrouter"
        # The stubbed merge answers absorb: false, and the reflection keeps the code's timeline: one era per period
        assert [(era["started_on"], era["ended_on"], era["periods"]) for era in profile.profile["taste_timeline"]] == [
            ("2022-01-01", "2022-01-03", 1),
            ("2020-01-01", "2020-01-03", 1),
        ]
        assert profile.profile["personality_archetype"] == "The Introspective Wanderer"
        assert profile.profile["life_phase_insights"] == [
            "Transition from high-energy rock to ambient introspection during 2022"
        ]
        assert profile.profile["musical_identity_summary"] is not None
        assert profile.profile["behavioral_traits"] == {
            "openness": 0.8,
            "adventurousness": 0.7,
            "nostalgia_bias": 0.4,
            "rhythmic_dependency": 0.6,
        }
        assert profile.profile["discovery_style"] == "The Deep Diver"

        stmt = select(func.count()).where(TasteProfileModel.user_id == user.id)
        count = (await async_session_db.execute(stmt)).scalar_one()
        assert count == 1

        rows = list(
            (await async_session_db.execute(select(LLMUsageModel).where(LLMUsageModel.user_id == user.id))).scalars()
        )
        # Saved period by period, each with its checkpoint, into the rows of one run
        assert len({row.run_id for row in rows}) == 1
        assert {(row.operation, row.step, row.profile_id, row.calls) for row in rows} == {
            (LLMOperation.TASTE_BUILD, "profiler segment", profile.id, 2),
            (LLMOperation.TASTE_BUILD, "profiler merge", profile.id, 1),
            (LLMOperation.TASTE_BUILD, "profiler reflect", profile.id, 1),
        }
        # The lease is released once the build ends.
        assert (
            await async_session_db.execute(select(func.count()).select_from(TasteProfileBuildModel))
        ).scalar_one() == 0

    async def test__llm_budget__exceeded__paused_at_checkpoint(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        async_session_db: AsyncSession,
    ) -> None:
        # 201 played tracks make 2 periods
        await UserTrackModelFactory.create_batch_async(size=201, user_id=user.id, played_count=1)

        with pytest.raises(LLMBudgetExceededError):
            await use_case.build_profile(
                user=user,
                config=dataclasses.replace(config, default_budgets={LLMBudgetPeriod.WEEK: Decimal("0.000001")}),
            )

        # The first period crossed the budget: checkpointed with its cost, the second never sent
        profile_db = (await async_session_db.execute(select(TasteProfileModel))).scalar_one()
        assert (profile_db.status, profile_db.checkpoint_batch_index) == (TasteProfileStatus.BUILDING, 1)
        assert set(await async_session_db.scalars(select(LLMUsageModel.step))) == {"profiler segment"}
        assert await async_session_db.scalar(select(TasteProfileBuildModel)) is None

    async def test__llm_budget__exceeded__paused_before_reflection(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        async_session_db: AsyncSession,
    ) -> None:
        # 1 period of 2 tracks
        await UserTrackModelFactory.create_batch_async(size=2, user_id=user.id, played_count=1)

        with pytest.raises(LLMBudgetExceededError):
            await use_case.build_profile(
                user=user,
                config=dataclasses.replace(config, default_budgets={LLMBudgetPeriod.WEEK: Decimal("0.000001")}),
            )

        profile_db = (await async_session_db.execute(select(TasteProfileModel))).scalar_one()
        assert (profile_db.status, profile_db.checkpoint_batch_index) == (TasteProfileStatus.BUILDING, 1)
        assert set(await async_session_db.scalars(select(LLMUsageModel.step))) == {"profiler segment"}

    async def test__upsert(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        async_session_db: AsyncSession,
    ) -> None:
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id, played_count=1)

        await use_case.build_profile(user=user, config=config)
        await use_case.build_profile(user=user, config=config)

        stmt = select(func.count()).where(TasteProfileModel.user_id == user.id)
        count = (await async_session_db.execute(stmt)).scalar_one()
        assert count == 1

    async def test__lease__held_by_another_build(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        async_session_db: AsyncSession,
    ) -> None:
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id, played_count=1)
        await TasteProfileBuildModelFactory.create_async(
            user_id=user.id,
            name=config.name,
            lease_until=datetime.now(UTC) + timedelta(minutes=10),
        )

        with pytest.raises(TasteProfileBuildInProgressError, match="is running"):
            await use_case.build_profile(user=user, config=config)

        # Refused before any LLM call: nothing paid, nothing written, and the other build keeps its lease.
        for model in (LLMUsageModel, TasteProfileModel, TasteProfileBuildModel):
            stmt = select(func.count()).select_from(model).where(model.user_id == user.id)
            assert (await async_session_db.execute(stmt)).scalar_one() == (model is TasteProfileBuildModel), model

    async def test__lease__expired__taken_over(
        self,
        user: User,
        use_case: BuildTasteProfileUseCase,
        config: BuildTasteProfileConfigInput,
        async_session_db: AsyncSession,
    ) -> None:
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id, played_count=1)
        # A build killed without releasing its lease.
        await TasteProfileBuildModelFactory.create_async(
            user_id=user.id,
            name=config.name,
            lease_until=datetime.now(UTC) - timedelta(minutes=10),
        )

        profile = await use_case.build_profile(user=user, config=config)

        assert profile.name == config.name
        stmt = (
            select(func.count()).select_from(TasteProfileBuildModel).where(TasteProfileBuildModel.user_id == user.id)
        )
        assert (await async_session_db.execute(stmt)).scalar_one() == 0
