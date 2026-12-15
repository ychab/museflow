import logging
import os
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest
from opentelemetry.sdk.metrics.export import NumberDataPoint

from museflow.domain.entities.user import User
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.infrastructure.adapters.database.models import EmailTokenModel
from museflow.infrastructure.adapters.database.models import JobModel
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.entrypoints.worker.tasks.job.sweep import job_sweep_task
from museflow.infrastructure.entrypoints.worker.tasks.job.sweep import job_sweep_work

from tests.conftest import MetricsCollector
from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.user import EmailTokenModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker
from tests.integration.infrastructure.entrypoints.worker.conftest import JobWaiter


class TestJobSweepTask:
    async def test__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        wait_for_job: JobWaiter,
    ) -> None:
        job_db = await JobModelFactory.create_async(
            status=JobStatus.RUNNING, heartbeat_at=datetime.now(UTC) - timedelta(hours=2)
        )

        job_sweep_task.apply_async()

        job_db = await wait_for_job(job_db.id, JobStatus.FAILED)
        assert job_db.error_code == JobErrorCode.STALLED


@pytest.mark.usefixtures("worker_wiring")
class TestJobSweepWork:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        file_storage: LocalFileStorage,
        file_storage_dir: Path,
        caplog: pytest.LogCaptureFixture,
        collect_metrics: MetricsCollector,
    ) -> None:
        stalled_db = await JobModelFactory.create_async(
            user_id=user.id,
            kind=JobKind.TRACK_HISTORY_IMPORT,
            status=JobStatus.RUNNING,
            heartbeat_at=datetime.now(UTC) - timedelta(hours=2),
        )
        old_db = await JobModelFactory.create_async(
            status=JobStatus.DONE, finished_at=datetime.now(UTC) - timedelta(days=31)
        )
        orphan_key = f"history/{uuid.uuid4()}/archive.zip"
        await file_storage.put(user_id=user.id, key=orphan_key, content=b"zip")
        two_hours_ago = (datetime.now(UTC) - timedelta(hours=2)).timestamp()
        for path in (file_storage_dir / str(user.id) / "history").rglob("*"):
            os.utime(path, (two_hours_ago, two_hours_ago))
        await EmailTokenModelFactory.create_async(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        live_db = await EmailTokenModelFactory.create_async(expires_at=datetime.now(UTC) + timedelta(hours=1))

        with caplog.at_level(logging.INFO):
            await job_sweep_work()

        await async_session_db.refresh(stalled_db)
        assert stalled_db.status == JobStatus.FAILED
        assert await async_session_db.scalar(select(JobModel).where(JobModel.id == old_db.id)) is None
        assert await file_storage.list_keys(user_id=user.id, prefix="history") == []
        email_token_ids = await async_session_db.scalars(select(EmailTokenModel.id))
        assert set(email_token_ids) == {live_db.id}
        assert (
            "Swept: 1 stalled job(s) failed, 1 old deleted, 1 orphan file(s) deleted, 1 expired email link(s) deleted"
            in caplog.text
        )
        points = collect_metrics()
        # No duration: the job ended when the sweep found it, not when its work stopped
        assert points.keys() == {"museflow.job.ended"}
        [ended] = points["museflow.job.ended"]
        assert isinstance(ended, NumberDataPoint)
        assert ended.value == 1
        assert ended.attributes == {
            "museflow.job.kind": JobKind.TRACK_HISTORY_IMPORT,
            "museflow.job.status": JobStatus.FAILED,
            "error.type": JobErrorCode.STALLED,
        }
