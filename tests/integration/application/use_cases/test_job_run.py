import os
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.job_run import RunJobUseCase
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobStatus
from museflow.domain.value_objects.job import JobError

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.user import UserPushSubscriptionModelFactory
from tests.integration.utils.wiremock import WireMockContext


class TestRunJobUseCase:
    async def test__start__finish(self, async_session_db: AsyncSession, uow: UnitOfWorkPort, user: User) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id)
        use_case = RunJobUseCase(user_id=user.id, job_id=job_db.id, uow=uow, push_sender=None)

        job = await use_case.start(resumed=False)
        done_job = await use_case.finish({"tracks_count": 3})

        assert job is not None
        assert job.status == JobStatus.RUNNING
        assert done_job is not None
        assert done_job.status == JobStatus.DONE
        await async_session_db.refresh(job_db)
        assert (job_db.status, job_db.result) == (JobStatus.DONE, {"tracks_count": 3})

    async def test__start__fail(self, async_session_db: AsyncSession, uow: UnitOfWorkPort, user: User) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id)
        use_case = RunJobUseCase(user_id=user.id, job_id=job_db.id, uow=uow, push_sender=None)

        await use_case.start(resumed=False)
        failed_job = await use_case.fail(JobError(code=JobErrorCode.UNEXPECTED))

        assert failed_job is not None
        assert failed_job.status == JobStatus.FAILED
        assert failed_job.error == JobError(code=JobErrorCode.UNEXPECTED)
        await async_session_db.refresh(job_db)
        assert (job_db.status, job_db.error_code) == (JobStatus.FAILED, JobErrorCode.UNEXPECTED)

    async def test__heartbeat__running(self, async_session_db: AsyncSession, uow: UnitOfWorkPort, user: User) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        use_case = RunJobUseCase(user_id=user.id, job_id=job_db.id, uow=uow, push_sender=None)

        running = await use_case.heartbeat()

        assert running is True
        await async_session_db.refresh(job_db)
        assert job_db.heartbeat_at is not None

    async def test__heartbeat__failed_meanwhile(self, uow: UnitOfWorkPort, user: User) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.FAILED)
        use_case = RunJobUseCase(user_id=user.id, job_id=job_db.id, uow=uow, push_sender=None)

        assert await use_case.heartbeat() is False

    @pytest.mark.wiremock("spotify")
    async def test__finish__notified(
        self,
        uow: UnitOfWorkPort,
        user: User,
        user_session: UserSession,
        push_sender: PushNotificationSenderPort,
        spotify_wiremock: WireMockContext,
    ) -> None:
        path = f"/push/{uuid.uuid4()}"
        spotify_wiremock.create_mapping(method="POST", url_path=path, status=201)
        await UserPushSubscriptionModelFactory.create_async(
            session_id=user_session.id, endpoint=f"{os.environ['WIREMOCK_SPOTIFY_ADMIN_URL']}{path}"
        )
        job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        use_case = RunJobUseCase(user_id=user.id, job_id=job_db.id, uow=uow, push_sender=push_sender)

        await use_case.finish(None)

        assert len(spotify_wiremock.get_requests(path)) == 1

    @pytest.mark.wiremock("spotify")
    async def test__fail__notified(
        self,
        uow: UnitOfWorkPort,
        user: User,
        user_session: UserSession,
        push_sender: PushNotificationSenderPort,
        spotify_wiremock: WireMockContext,
    ) -> None:
        path = f"/push/{uuid.uuid4()}"
        spotify_wiremock.create_mapping(method="POST", url_path=path, status=201)
        await UserPushSubscriptionModelFactory.create_async(
            session_id=user_session.id, endpoint=f"{os.environ['WIREMOCK_SPOTIFY_ADMIN_URL']}{path}"
        )
        job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        use_case = RunJobUseCase(user_id=user.id, job_id=job_db.id, uow=uow, push_sender=push_sender)

        await use_case.fail(JobError(code=JobErrorCode.UNEXPECTED))

        assert len(spotify_wiremock.get_requests(path)) == 1
