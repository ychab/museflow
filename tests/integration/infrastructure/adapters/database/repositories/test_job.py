import asyncio
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from museflow.application.ports.repositories.job import JobRepository
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.exceptions import JobAlreadyActiveError
from museflow.domain.value_objects.job import JobError
from museflow.infrastructure.adapters.database.models import JobModel
from museflow.infrastructure.adapters.database.repositories.job import JobSQLRepository

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.user import UserModelFactory

NOW: Final[datetime] = datetime(2026, 1, 1, tzinfo=UTC)


class TestJobSQLRepository:
    @pytest.fixture
    def job_repository(self, async_session_db: AsyncSession) -> JobRepository:
        return JobSQLRepository(async_session_db)

    @pytest.fixture
    async def job_db(self, request: pytest.FixtureRequest, user: User) -> JobModel:
        return await JobModelFactory.create_async(user_id=user.id, **getattr(request, "param", {}))

    async def test__create__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_repository: JobRepository,
    ) -> None:
        job_in = Job(user_id=user.id, kind=JobKind.TRACK_HISTORY_IMPORT, input={"chunk_size": 500})

        job = await job_repository.create(job_in)

        assert job.id == job_in.id
        assert job.status == JobStatus.PENDING
        assert job.input == {"chunk_size": 500}
        assert job.trace_context is None
        job_db = (await async_session_db.execute(select(JobModel).where(JobModel.id == job.id))).scalar_one()
        assert job_db.published_at is None

    async def test__create__trace_context(self, user: User, job_repository: JobRepository) -> None:
        job_in = Job(user_id=user.id, kind=JobKind.TRACK_HISTORY_IMPORT)

        with TracerProvider().get_tracer("tests").start_as_current_span("request") as span:
            job = await job_repository.create(job_in)

        # The W3C traceparent of the request's span: version, trace, span, flags
        span_context = span.get_span_context()
        trace_id = trace.format_trace_id(span_context.trace_id)
        span_id = trace.format_span_id(span_context.span_id)
        assert job.trace_context == f"00-{trace_id}-{span_id}-{span_context.trace_flags:02x}"

    @pytest.mark.parametrize("job_db", [{"status": JobStatus.PENDING}, {"status": JobStatus.RUNNING}], indirect=True)
    async def test__create__active__conflict(
        self,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        with pytest.raises(JobAlreadyActiveError):
            await job_repository.create(Job(user_id=user.id, kind=job_db.kind))

    @pytest.mark.parametrize("job_db", [{"status": JobStatus.DONE}, {"status": JobStatus.FAILED}], indirect=True)
    async def test__create__ended__new_one(
        self,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        job = await job_repository.create(Job(user_id=user.id, kind=job_db.kind))

        assert job.id != job_db.id

    async def test__create__other_user__new_one(self, job_db: JobModel, job_repository: JobRepository) -> None:
        other_user = await UserModelFactory.create_async()

        job = await job_repository.create(Job(user_id=other_user.id, kind=job_db.kind))

        assert job.user_id == other_user.id

    @pytest.mark.parametrize(
        "job_db", [{"kind": JobKind.TRACK_HISTORY_IMPORT, "status": JobStatus.PENDING}], indirect=True
    )
    async def test__create__other_kind__new_one(
        self,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        job = await job_repository.create(Job(user_id=user.id, kind=JobKind.TASTE_BUILD))

        assert job.id != job_db.id

    async def test__get__nominal(self, user: User, job_db: JobModel, job_repository: JobRepository) -> None:
        job = await job_repository.get(user.id, job_db.id)

        assert job is not None
        assert job.id == job_db.id

    async def test__get__other_user(self, job_db: JobModel, job_repository: JobRepository) -> None:
        assert await job_repository.get(uuid.uuid4(), job_db.id) is None

    async def test__get_list__paged(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_repository: JobRepository,
    ) -> None:
        jobs_db = [await JobModelFactory.create_async(user_id=user.id, status=JobStatus.DONE) for _ in range(3)]
        # The database sets the creation time
        for job_db, days in zip(jobs_db, (0, 2, 1), strict=True):
            await async_session_db.execute(
                update(JobModel).where(JobModel.id == job_db.id).values(created_at=NOW + timedelta(days=days))
            )
        await JobModelFactory.create_async()

        jobs = await job_repository.get_list(user.id, limit=2, offset=0)
        total = await job_repository.count(user.id)

        assert [job.id for job in jobs] == [jobs_db[1].id, jobs_db[2].id]
        assert total == 3

    async def test__get_unpublished__oldest_first(
        self,
        async_session_db: AsyncSession,
        job_repository: JobRepository,
    ) -> None:
        newer_db = await JobModelFactory.create_async()
        older_db = await JobModelFactory.create_async()
        # The database sets the creation time
        await async_session_db.execute(
            update(JobModel).where(JobModel.id == newer_db.id).values(created_at=NOW + timedelta(days=1))
        )
        await async_session_db.execute(update(JobModel).where(JobModel.id == older_db.id).values(created_at=NOW))
        await JobModelFactory.create_async(published_at=NOW)

        jobs = await job_repository.get_unpublished(limit=10)

        assert [job.id for job in jobs] == [older_db.id, newer_db.id]

    async def test__mark_published__nominal(
        self,
        async_session_db: AsyncSession,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        await job_repository.mark_published([job_db.id])

        await async_session_db.refresh(job_db)
        assert job_db.published_at is not None
        assert await job_repository.get_unpublished(limit=10) == []

    async def test__start__pending(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        job = await job_repository.start(user.id, job_db.id, resumed=False)

        assert job is not None
        assert job.status == JobStatus.RUNNING
        assert job.started_at is not None
        await async_session_db.refresh(job_db)
        assert job_db.heartbeat_at is not None

    @pytest.mark.parametrize(
        "job_db",
        [{"status": JobStatus.RUNNING, "started_at": NOW}],
        indirect=True,
    )
    async def test__start__running__resumed(
        self,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        job = await job_repository.start(user.id, job_db.id, resumed=True)

        assert job is not None
        assert job.status == JobStatus.RUNNING
        assert job.started_at == job_db.started_at

    @pytest.mark.parametrize("job_db", [{"status": JobStatus.RUNNING}], indirect=True)
    async def test__start__running__duplicate(
        self,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        assert await job_repository.start(user.id, job_db.id, resumed=False) is None

    @pytest.mark.parametrize("resumed", [False, True])
    @pytest.mark.parametrize("job_db", [{"status": JobStatus.DONE}, {"status": JobStatus.FAILED}], indirect=True)
    async def test__start__ended(
        self,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
        resumed: bool,
    ) -> None:
        assert await job_repository.start(user.id, job_db.id, resumed=resumed) is None

    async def test__start__other_user(self, job_db: JobModel, job_repository: JobRepository) -> None:
        assert await job_repository.start(uuid.uuid4(), job_db.id, resumed=False) is None

    async def test__start__concurrent__one_wins(
        self,
        async_session_trans: AsyncSession,
        async_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        job_db = await JobModelFactory.create_async()
        await async_session_trans.commit()

        async def start() -> Job | None:
            async with async_session_factory() as session, session.begin():
                return await JobSQLRepository(session).start(job_db.user_id, job_db.id, resumed=False)

        jobs = await asyncio.gather(start(), start())

        assert sorted(job is not None for job in jobs) == [False, True]

    @pytest.mark.parametrize("job_db", [{"status": JobStatus.RUNNING}], indirect=True)
    async def test__finish__running(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        job = await job_repository.finish(user.id, job_db.id, {"tracks_count": 12})

        assert job is not None
        assert job.status == JobStatus.DONE
        assert job.finished_at is not None
        await async_session_db.refresh(job_db)
        assert job_db.status == JobStatus.DONE
        assert job_db.result == {"tracks_count": 12}
        assert job_db.finished_at is not None

    @pytest.mark.parametrize("job_db", [{"status": JobStatus.RUNNING}], indirect=True)
    async def test__fail__running(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        error = JobError(code=JobErrorCode.LLM_BUDGET_EXCEEDED, retry_at=NOW + timedelta(days=1))

        job = await job_repository.fail(user.id, job_db.id, error)

        assert job is not None
        assert job.error == error
        assert job.finished_at is not None
        await async_session_db.refresh(job_db)
        assert job_db.status == JobStatus.FAILED
        assert job_db.error_code == JobErrorCode.LLM_BUDGET_EXCEEDED
        assert job_db.error_retry_at == NOW + timedelta(days=1)

    async def test__finish__pending__unchanged(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        job = await job_repository.finish(user.id, job_db.id, None)

        assert job is None
        await async_session_db.refresh(job_db)
        assert job_db.status == JobStatus.PENDING

    @pytest.mark.parametrize("job_db", [{"status": JobStatus.RUNNING, "heartbeat_at": NOW}], indirect=True)
    async def test__heartbeat__running(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        running = await job_repository.heartbeat(user.id, job_db.id)

        assert running is True
        await async_session_db.refresh(job_db)
        assert job_db.heartbeat_at is not None
        assert job_db.heartbeat_at > NOW

    @pytest.mark.parametrize("job_db", [{"status": JobStatus.FAILED, "heartbeat_at": NOW}], indirect=True)
    async def test__heartbeat__no_longer_running(
        self,
        async_session_db: AsyncSession,
        user: User,
        job_db: JobModel,
        job_repository: JobRepository,
    ) -> None:
        running = await job_repository.heartbeat(user.id, job_db.id)

        assert running is False
        await async_session_db.refresh(job_db)
        assert job_db.heartbeat_at == NOW

    async def test__fail_stalled__nominal(
        self,
        async_session_db: AsyncSession,
        job_repository: JobRepository,
    ) -> None:
        stalled_db = await JobModelFactory.create_async(status=JobStatus.RUNNING, heartbeat_at=NOW)
        alive_db = await JobModelFactory.create_async(
            status=JobStatus.RUNNING, heartbeat_at=datetime.now(UTC) - timedelta(minutes=5)
        )
        pending_db = await JobModelFactory.create_async(status=JobStatus.PENDING)

        jobs = await job_repository.fail_stalled(timedelta(hours=1), error=JobError(code=JobErrorCode.STALLED))

        assert [job.id for job in jobs] == [stalled_db.id]
        assert jobs[0].status == JobStatus.FAILED
        assert jobs[0].error == JobError(code=JobErrorCode.STALLED)
        assert jobs[0].finished_at is not None
        await async_session_db.refresh(alive_db)
        assert alive_db.status == JobStatus.RUNNING
        await async_session_db.refresh(pending_db)
        assert pending_db.status == JobStatus.PENDING

    async def test__delete_ended__nominal(
        self,
        async_session_db: AsyncSession,
        job_repository: JobRepository,
    ) -> None:
        old_done_db = await JobModelFactory.create_async(status=JobStatus.DONE, finished_at=NOW)
        old_failed_db = await JobModelFactory.create_async(status=JobStatus.FAILED, finished_at=NOW)
        recent_db = await JobModelFactory.create_async(status=JobStatus.DONE, finished_at=datetime.now(UTC))
        running_db = await JobModelFactory.create_async(status=JobStatus.RUNNING, started_at=NOW)

        deleted_count = await job_repository.delete_ended(timedelta(days=30))

        assert deleted_count == 2
        remaining_ids = set((await async_session_db.execute(select(JobModel.id))).scalars())
        assert old_done_db.id not in remaining_ids
        assert old_failed_db.id not in remaining_ids
        assert {recent_db.id, running_db.id} <= remaining_ids

    async def test__get_active_ids__nominal(self, job_repository: JobRepository) -> None:
        pending_db = await JobModelFactory.create_async(status=JobStatus.PENDING)
        running_db = await JobModelFactory.create_async(status=JobStatus.RUNNING)
        ended_db = await JobModelFactory.create_async(status=JobStatus.FAILED)

        active_ids = await job_repository.get_active_ids([pending_db.id, running_db.id, ended_db.id, uuid.uuid4()])

        assert active_ids == {pending_db.id, running_db.id}
