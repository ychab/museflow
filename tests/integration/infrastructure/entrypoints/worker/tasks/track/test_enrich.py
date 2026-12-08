from decimal import Decimal
from typing import Final

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

import anyio
import pytest

from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.inputs.enrich import EnrichTracksJobInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_enrich_queue import queue_track_enrichment
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import MoodTag
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.infrastructure.adapters.database.models import JobModel
from museflow.infrastructure.adapters.database.models import LLMUsageModel
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_task
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import track_enrich_work

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker
from tests.integration.infrastructure.entrypoints.worker.conftest import WAIT_TIMEOUT_SECONDS
from tests.integration.infrastructure.entrypoints.worker.conftest import JobWaiter
from tests.integration.utils.wiremock import WireMockContext

# What the enricher reply of the WireMock fixture costs ($0.0001958), at the precision of the usage column
BATCH_COST: Final[Decimal] = Decimal("0.000196")


@pytest.fixture
async def job(request: pytest.FixtureRequest, user: User) -> Job:
    """The job, as the API records it."""
    job_db = await JobModelFactory.create_async(
        user_id=user.id,
        kind=JobKind.TRACK_ENRICH,
        input=EnrichTracksJobInput().model_dump(mode="json"),
        **getattr(request, "param", {}),
    )
    return job_db.to_entity()


@pytest.mark.wiremock("openrouter")
class TestTrackEnrichTask:
    async def test__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        job: Job,
        wait_for_job: JobWaiter,
    ) -> None:
        track_db = await TrackModelFactory.create_async(user_id=user.id)

        track_enrich_task.apply_async(args=(str(job.id), str(job.user_id)), task_id=str(job.id))

        job_db = await wait_for_job(job.id, JobStatus.DONE)
        assert job_db.result == {"enriched_count": 1, "error_count": 0, "not_found_count": 0}
        await async_session_trans.refresh(track_db)
        assert track_db.genres == [GenreTag.FOLK, GenreTag.INDIE_FOLK]
        usage_db = (await async_session_trans.execute(select(LLMUsageModel))).scalar_one()
        assert usage_db.calls == 1
        assert f"Job {job_db.id}: LLM cost $0.0002" in worker.logs

    async def test__killed__batches_done_recorded(
        self,
        openrouter_wiremock: WireMockContext,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        user: User,
        job: Job,
    ) -> None:
        # Three batches: the first two answered, the third answered too late, as the worker is killed while it waits
        for required_state, new_state, delay in [
            ("Started", "second", None),
            ("second", "third", None),
            ("third", None, 60_000),
        ]:
            openrouter_wiremock.create_mapping(
                method="POST",
                url_path="/chat/completions",
                status=200,
                body_file_name="chat_completions_enricher.json",
                fixed_delay_milliseconds=delay,
                scenario_name="enrichment killed",
                required_state=required_state,
                new_state=new_state,
            )
        await TrackModelFactory.create_batch_async(2 * EnrichTracksConfigInput().batch_size + 1, user_id=user.id)

        track_enrich_task.apply_async(args=(str(job.id), str(job.user_id)), task_id=str(job.id))
        with anyio.fail_after(WAIT_TIMEOUT_SECONDS):
            while await async_session_trans.scalar(select(func.sum(LLMUsageModel.calls))) != 2:
                await anyio.sleep(0.2)
        worker.kill()

        # What the two batches cost outlives the process, which never reached the end of its run
        usage_db = (await async_session_trans.execute(select(LLMUsageModel))).scalar_one()
        assert (usage_db.calls, usage_db.cost) == (2, 2 * BATCH_COST)
        job_db = await async_session_trans.get_one(JobModel, job.id, populate_existing=True)
        assert job_db.status == JobStatus.RUNNING


@pytest.mark.usefixtures("worker_wiring", "openrouter_settings_wiremock")
@pytest.mark.wiremock("openrouter")
class TestTrackEnrichWork:
    @pytest.mark.parametrize("job", [{"status": JobStatus.RUNNING}], indirect=True)
    async def test__redelivered__resumed(self, async_session_db: AsyncSession, user: User, job: Job) -> None:
        # Its first try died after enriching the first track: the job is left running
        done_db = await TrackModelFactory.create_async(
            user_id=user.id,
            genres=[GenreTag.JAZZ],
            moods=[MoodTag.CHILL],
            locales=[],
        )
        left_db = await TrackModelFactory.create_async(user_id=user.id)

        report = await track_enrich_work(job)

        assert report.enriched_count == 1
        await async_session_db.refresh(done_db)
        await async_session_db.refresh(left_db)
        assert done_db.genres == [GenreTag.JAZZ]
        assert left_db.genres == [GenreTag.FOLK, GenreTag.INDIE_FOLK]
        # One batch paid: the track the first try enriched was not sent again
        usage_db = (await async_session_db.execute(select(LLMUsageModel))).scalar_one()
        assert usage_db.calls == 1

    async def test__llm_budget__exceeded__stops_after_the_batch(
        self,
        async_session_db: AsyncSession,
        user: User,
        job: Job,
    ) -> None:
        # The user's own budget is crossed by the first batch, the default left far above
        await LLMBudgetModelFactory.create_async(
            user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal("0.0001")
        )
        await TrackModelFactory.create_batch_async(EnrichTracksConfigInput().batch_size + 1, user_id=user.id)

        with pytest.raises(LLMBudgetExceededError):
            await track_enrich_work(job)

        # The first batch stays saved with its cost (the WireMock reply enriches one track of it); the second is never
        # sent, its track left for a job after the period
        genres = list(await async_session_db.scalars(select(TrackModel.genres)))
        assert sum(1 for track_genres in genres if track_genres) == 1
        usage_db = (await async_session_db.execute(select(LLMUsageModel))).scalar_one()
        assert (usage_db.calls, usage_db.cost) == (1, BATCH_COST)

    async def test__reset__redelivered__resumed(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        user: User,
    ) -> None:
        done_db = await TrackModelFactory.create_async(user_id=user.id, genres=[GenreTag.JAZZ], moods=[MoodTag.CHILL])
        left_db = await TrackModelFactory.create_async(user_id=user.id, genres=[GenreTag.JAZZ], moods=[MoodTag.CHILL])
        job = await queue_track_enrichment(
            user=user,
            job_in=EnrichTracksJobInput(fields=frozenset({EnrichField.GENRE}), reset=True),
            default_budgets={},
            uow=uow,
        )
        # Its first try died after enriching the first track again: the job is left running
        await async_session_db.execute(
            update(TrackModel).where(TrackModel.id == done_db.id).values(genres=[GenreTag.SMOOTH_JAZZ])
        )
        await async_session_db.execute(update(JobModel).where(JobModel.id == job.id).values(status=JobStatus.RUNNING))
        await async_session_db.commit()

        report = await track_enrich_work(job)

        assert report.enriched_count == 1
        await async_session_db.refresh(done_db)
        await async_session_db.refresh(left_db)
        assert done_db.genres == [GenreTag.SMOOTH_JAZZ]
        assert left_db.genres == [GenreTag.FOLK, GenreTag.INDIE_FOLK]
        # The reset is paid once: the track the first try enriched again was not sent again
        usage_db = (await async_session_db.execute(select(LLMUsageModel))).scalar_one()
        assert usage_db.calls == 1
