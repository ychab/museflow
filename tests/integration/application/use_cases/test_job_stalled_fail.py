import logging
import os
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.job_stalled_fail import fail_stalled_jobs
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobStatus

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.user import UserPushSubscriptionModelFactory
from tests.integration.utils.wiremock import WireMockContext


class TestFailStalledJobs:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        job_db = await JobModelFactory.create_async(
            status=JobStatus.RUNNING, heartbeat_at=datetime.now(UTC) - timedelta(hours=2)
        )

        with caplog.at_level(logging.WARNING):
            jobs = await fail_stalled_jobs(timedelta(hours=1), uow=uow, push_sender=None)

        assert [job.id for job in jobs] == [job_db.id]
        await async_session_db.refresh(job_db)
        assert (job_db.status, job_db.error_code) == (JobStatus.FAILED, JobErrorCode.STALLED)
        assert f"Job {job_db.id} failed: no heartbeat for 1:00:00" in caplog.text

    @pytest.mark.wiremock("spotify")
    async def test__notified(
        self,
        uow: UnitOfWorkPort,
        user_session: UserSession,
        push_sender: PushNotificationSenderPort,
        spotify_wiremock: WireMockContext,
    ) -> None:
        path = f"/push/{uuid.uuid4()}"
        spotify_wiremock.create_mapping(method="POST", url_path=path, status=201)
        await UserPushSubscriptionModelFactory.create_async(
            session_id=user_session.id, endpoint=f"{os.environ['WIREMOCK_SPOTIFY_ADMIN_URL']}{path}"
        )
        await JobModelFactory.create_async(
            user_id=user_session.user_id,
            status=JobStatus.RUNNING,
            heartbeat_at=datetime.now(UTC) - timedelta(hours=2),
        )

        await fail_stalled_jobs(timedelta(hours=1), uow=uow, push_sender=push_sender)

        assert len(spotify_wiremock.get_requests(path)) == 1
