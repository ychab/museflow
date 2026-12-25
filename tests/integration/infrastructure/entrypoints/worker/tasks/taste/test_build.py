from datetime import UTC
from datetime import datetime
from datetime import timedelta
from decimal import Decimal

from pydantic import TypeAdapter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.taste import BuildTasteProfileJobInput
from museflow.application.ports.cache import JobProgressCachePort
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import ProgressStep
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import TasteProfileBuildPausedError
from museflow.domain.value_objects.job import JobProgress
from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.infrastructure.adapters.database.models import LLMUsageModel
from museflow.infrastructure.adapters.database.models import TasteProfileBuildModel
from museflow.infrastructure.adapters.database.models import TasteProfileModel
from museflow.infrastructure.entrypoints.worker.tasks.taste.build import TasteBuildJobResult
from museflow.infrastructure.entrypoints.worker.tasks.taste.build import taste_build_task
from museflow.infrastructure.entrypoints.worker.tasks.taste.build import taste_build_work

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.taste import TasteProfileBuildModelFactory
from tests.integration.factories.models.taste import TasteProfileDataFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker
from tests.integration.infrastructure.entrypoints.worker.conftest import JobWaiter
from tests.integration.utils.wiremock import WireMockContext
from tests.unit.factories.value_objects.taste import ListeningPeriodFactory
from tests.unit.factories.value_objects.taste import PeriodTrackFactory


@pytest.fixture
async def job(request: pytest.FixtureRequest, user: User) -> Job:
    """The job, as the API records it."""
    job_db = await JobModelFactory.create_async(
        user_id=user.id,
        kind=JobKind.TASTE_BUILD,
        input=BuildTasteProfileJobInput(title="Winter").model_dump(mode="json"),
        **getattr(request, "param", {}),
    )
    return job_db.to_entity()


@pytest.mark.wiremock("openrouter")
class TestTasteBuildTask:
    async def test__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        job: Job,
        wait_for_job: JobWaiter,
    ) -> None:
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id, played_count=1)

        taste_build_task.apply_async(args=(str(job.id), str(job.user_id)), task_id=str(job.id))

        job_db = await wait_for_job(job.id, JobStatus.DONE)
        assert job_db.result == {"name": "winter", "tracks_count": 3}
        profile_db = (await async_session_trans.execute(select(TasteProfileModel))).scalar_one()
        assert (profile_db.title, profile_db.status) == ("Winter", TasteProfileStatus.FINISHED)
        # One period, then the reflection
        assert set(await async_session_trans.scalars(select(LLMUsageModel.step))) == {
            "profiler segment",
            "profiler reflect",
        }
        assert await async_session_trans.scalar(select(TasteProfileBuildModel)) is None
        assert f"Job {job_db.id}: LLM cost $" in worker.logs


@pytest.mark.usefixtures("worker_wiring", "openrouter_settings_wiremock")
class TestTasteBuildWork:
    @pytest.mark.wiremock("openrouter")
    async def test__paused__raised(
        self,
        openrouter_wiremock: WireMockContext,
        async_session_db: AsyncSession,
        job_progress_cache: JobProgressCachePort,
        user: User,
        job: Job,
    ) -> None:
        # The segment answered, the reflection rate-limited past the retries of the adapter
        openrouter_wiremock.create_mapping(
            method="POST",
            url_path="/chat/completions",
            status=429,
            json_body={"error": {"message": "Rate limit exceeded", "code": 429}},
            scenario_name="build paused",
            required_state="reflect",
        )
        openrouter_wiremock.create_mapping(
            method="POST",
            url_path="/chat/completions",
            status=200,
            body_file_name="chat_completions_profiler_segment.json",
            scenario_name="build paused",
            required_state="Started",
            new_state="reflect",
        )
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id, played_count=1)

        with pytest.raises(TasteProfileBuildPausedError):
            await taste_build_work(job)

        profile_db = (await async_session_db.execute(select(TasteProfileModel))).scalar_one()
        assert (profile_db.status, profile_db.checkpoint_batch_index) == (TasteProfileStatus.BUILDING, 1)
        assert await async_session_db.scalar(select(TasteProfileBuildModel)) is None
        # The period stays paid and saved: the same request queues a job that resumes after it
        assert set(await async_session_db.scalars(select(LLMUsageModel.step))) == {"profiler segment"}
        assert await job_progress_cache.get_many([job.id]) == {job.id: JobProgress(step=ProgressStep.TASTE_REFLECT)}

    @pytest.mark.wiremock("openrouter")
    async def test__llm_budget__exceeded__paused(
        self,
        async_session_db: AsyncSession,
        user: User,
        job: Job,
    ) -> None:
        # The user's own budget is crossed by the only period, the default left far above
        await LLMBudgetModelFactory.create_async(
            user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal("0.000001")
        )
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id, played_count=1)

        with pytest.raises(LLMBudgetExceededError):
            await taste_build_work(job)

        profile_db = (await async_session_db.execute(select(TasteProfileModel))).scalar_one()
        assert (profile_db.status, profile_db.checkpoint_batch_index) == (TasteProfileStatus.BUILDING, 1)
        assert await async_session_db.scalar(select(TasteProfileBuildModel)) is None
        # The period stays paid and saved, the reflection never sent: a job after the period resumes before it
        assert set(await async_session_db.scalars(select(LLMUsageModel.step))) == {"profiler segment"}

    @pytest.mark.wiremock("openrouter")
    @pytest.mark.parametrize("job", [{"status": JobStatus.RUNNING}], indirect=True)
    async def test__redelivered__lease_of_its_dead_try__taken_over(
        self,
        async_session_db: AsyncSession,
        user: User,
        job: Job,
    ) -> None:
        # Its first try died after the only period, its lease still unexpired: the job is left running. It cut one
        # period of 3 tracks; 5 are played by now.
        await UserTrackModelFactory.create_batch_async(size=5, user_id=user.id, played_count=1)
        period = ListeningPeriodFactory.build(tracks=PeriodTrackFactory.batch(size=3))
        await TasteProfileModelFactory.create_async(
            user_id=user.id,
            name="winter",
            status=TasteProfileStatus.BUILDING,
            checkpoint_profile=TasteProfileDataFactory.build(),
            checkpoint_batch_index=1,
            checkpoint_periods=TypeAdapter(list[ListeningPeriod]).dump_python([period], mode="json"),
        )
        await TasteProfileBuildModelFactory.create_async(
            user_id=user.id,
            name="winter",
            job_id=job.id,
            lease_until=datetime.now(UTC) + timedelta(minutes=10),
        )

        result = await taste_build_work(job)

        assert result == TasteBuildJobResult(name="winter", tracks_count=3)
        profile_db = (await async_session_db.execute(select(TasteProfileModel))).scalar_one()
        assert profile_db.status == TasteProfileStatus.FINISHED
        # Resumed after the period its dead try saved, on the tracks it cut
        assert set(await async_session_db.scalars(select(LLMUsageModel.step))) == {"profiler reflect"}
        assert await async_session_db.scalar(select(TasteProfileBuildModel)) is None

    @pytest.mark.parametrize("job", [{"status": JobStatus.RUNNING}], indirect=True)
    async def test__redelivered__finished__returned_without_build(
        self,
        async_session_db: AsyncSession,
        user: User,
        job: Job,
    ) -> None:
        # Its first try died once the profile was saved, before the job was done
        await TasteProfileModelFactory.create_async(user_id=user.id, name="winter", tracks_count=120)

        result = await taste_build_work(job)

        assert result == TasteBuildJobResult(name="winter", tracks_count=120)
        assert await async_session_db.scalar(select(LLMUsageModel)) is None
        assert await async_session_db.scalar(select(TasteProfileBuildModel)) is None
