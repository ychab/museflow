import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.job_stalled_fail import fail_stalled_jobs
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobStatus

from tests.integration.factories.models.job import JobModelFactory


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
            jobs = await fail_stalled_jobs(timedelta(hours=1), uow=uow)

        assert [job.id for job in jobs] == [job_db.id]
        await async_session_db.refresh(job_db)
        assert (job_db.status, job_db.error_code) == (JobStatus.FAILED, JobErrorCode.STALLED)
        assert f"Job {job_db.id} failed: no heartbeat for 1:00:00" in caplog.text
