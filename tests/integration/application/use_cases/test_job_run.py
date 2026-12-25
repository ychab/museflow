import os
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.job_run import RunJobUseCase
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobStatus
from museflow.domain.enums import ProgressStep
from museflow.domain.value_objects.job import JobError
from museflow.domain.value_objects.job import JobProgress

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.user import UserPushSubscriptionModelFactory
from tests.integration.utils.wiremock import WireMockContext


class TestRunJobUseCase:
    @pytest.fixture
    async def running_job(self, user: User) -> Job:
        return (await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)).to_entity()

    @pytest.fixture
    async def push_path(self, user_session: UserSession, spotify_wiremock: WireMockContext) -> str:
        """The path of the user's device at its push service, which takes what is sent to it."""
        path = f"/push/{uuid.uuid4()}"
        spotify_wiremock.create_mapping(method="POST", url_path=path, status=201)
        await UserPushSubscriptionModelFactory.create_async(
            session_id=user_session.id, endpoint=f"{os.environ['WIREMOCK_SPOTIFY_ADMIN_URL']}{path}"
        )
        return path

    async def test__start__finish(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        job_progress_cache: JobProgressCachePort,
        user: User,
    ) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id)
        use_case = RunJobUseCase(
            user_id=user.id,
            job_id=job_db.id,
            uow=uow,
            push_sender=None,
            job_progress_cache=job_progress_cache,
        )

        job = await use_case.start(resumed=False)
        done_job = await use_case.finish({"tracks_count": 3})

        assert job is not None
        assert job.status == JobStatus.RUNNING
        assert done_job is not None
        assert done_job.status == JobStatus.DONE
        await async_session_db.refresh(job_db)
        assert (job_db.status, job_db.result) == (JobStatus.DONE, {"tracks_count": 3})

    async def test__start__fail(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        job_progress_cache: JobProgressCachePort,
        user: User,
    ) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id)
        use_case = RunJobUseCase(
            user_id=user.id,
            job_id=job_db.id,
            uow=uow,
            push_sender=None,
            job_progress_cache=job_progress_cache,
        )

        await use_case.start(resumed=False)
        failed_job = await use_case.fail(JobError(code=JobErrorCode.UNEXPECTED))

        assert failed_job is not None
        assert failed_job.status == JobStatus.FAILED
        assert failed_job.error == JobError(code=JobErrorCode.UNEXPECTED)
        await async_session_db.refresh(job_db)
        assert (job_db.status, job_db.error_code) == (JobStatus.FAILED, JobErrorCode.UNEXPECTED)

    async def test__start__resumed__progress_cleared(
        self,
        uow: UnitOfWorkPort,
        job_progress_cache: JobProgressCachePort,
        running_job: Job,
    ) -> None:
        # Left by the attempt that died
        await job_progress_cache.set(running_job.id, JobProgress(step=ProgressStep.HISTORY_SAVE, done=200, total=400))
        use_case = RunJobUseCase(
            user_id=running_job.user_id,
            job_id=running_job.id,
            uow=uow,
            push_sender=None,
            job_progress_cache=job_progress_cache,
        )

        await use_case.start(resumed=True)

        assert await job_progress_cache.get_many([running_job.id]) == {}

    async def test__heartbeat__running(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        job_progress_cache: JobProgressCachePort,
        user: User,
    ) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        use_case = RunJobUseCase(
            user_id=user.id,
            job_id=job_db.id,
            uow=uow,
            push_sender=None,
            job_progress_cache=job_progress_cache,
        )

        running = await use_case.heartbeat()

        assert running is True
        await async_session_db.refresh(job_db)
        assert job_db.heartbeat_at is not None

    async def test__heartbeat__failed_meanwhile(
        self,
        uow: UnitOfWorkPort,
        job_progress_cache: JobProgressCachePort,
        user: User,
    ) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.FAILED)
        use_case = RunJobUseCase(
            user_id=user.id,
            job_id=job_db.id,
            uow=uow,
            push_sender=None,
            job_progress_cache=job_progress_cache,
        )

        assert await use_case.heartbeat() is False

    @pytest.mark.wiremock("spotify")
    async def test__finish__notified(
        self,
        uow: UnitOfWorkPort,
        push_sender: PushNotificationSenderPort,
        job_progress_cache: JobProgressCachePort,
        spotify_wiremock: WireMockContext,
        running_job: Job,
        push_path: str,
    ) -> None:
        use_case = RunJobUseCase(
            user_id=running_job.user_id,
            job_id=running_job.id,
            uow=uow,
            push_sender=push_sender,
            job_progress_cache=job_progress_cache,
        )

        await use_case.finish(None)

        assert len(spotify_wiremock.get_requests(push_path)) == 1

    @pytest.mark.wiremock("spotify")
    async def test__fail__notified(
        self,
        uow: UnitOfWorkPort,
        push_sender: PushNotificationSenderPort,
        job_progress_cache: JobProgressCachePort,
        spotify_wiremock: WireMockContext,
        running_job: Job,
        push_path: str,
    ) -> None:
        use_case = RunJobUseCase(
            user_id=running_job.user_id,
            job_id=running_job.id,
            uow=uow,
            push_sender=push_sender,
            job_progress_cache=job_progress_cache,
        )

        await use_case.fail(JobError(code=JobErrorCode.UNEXPECTED))

        assert len(spotify_wiremock.get_requests(push_path)) == 1
