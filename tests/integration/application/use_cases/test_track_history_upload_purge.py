import os
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_history_upload_purge import purge_history_uploads
from museflow.domain.entities.user import User
from museflow.domain.enums import JobStatus
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.adapters.storage.s3 import S3FileStorage

from tests.integration.factories.models.job import JobModelFactory


class TestPurgeHistoryUploads:
    async def test__nominal(
        self,
        user: User,
        uow: UnitOfWorkPort,
        file_storage: LocalFileStorage,
        file_storage_dir: Path,
    ) -> None:
        active_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        failed_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.FAILED)
        unknown_id = uuid.uuid4()
        two_hours_ago = (datetime.now(UTC) - timedelta(hours=2)).timestamp()
        for name in (active_db.id, failed_db.id, unknown_id, "no-job-id"):
            await file_storage.put(user_id=user.id, key=f"history/{name}/archive.zip", content=b"zip")
            os.utime(file_storage_dir / str(user.id) / "history" / str(name) / "archive.zip", (two_hours_ago,) * 2)
        await file_storage.put(user_id=user.id, key=f"history/{uuid.uuid4()}/archive.zip", content=b"zip")

        deleted_count = await purge_history_uploads(timedelta(hours=1), uow=uow, file_storage=file_storage)

        # The active job's upload and the recent one stay; the failed job's, the unknown job's, the unnamed one go
        assert deleted_count == 3
        assert len(await file_storage.list_keys(user_id=user.id, prefix="history")) == 2
        assert await file_storage.list_keys(user_id=user.id, prefix=f"history/{active_db.id}") == [
            f"history/{active_db.id}/archive.zip"
        ]

    async def test__s3(self, user: User, uow: UnitOfWorkPort, s3_file_storage: S3FileStorage) -> None:
        active_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        for name in (active_db.id, uuid.uuid4()):
            await s3_file_storage.put(user_id=user.id, key=f"history/{name}/archive.zip", content=b"zip")

        # The dates are the bucket's, set at the upload: every file is old enough here
        deleted_count = await purge_history_uploads(timedelta(0), uow=uow, file_storage=s3_file_storage)

        assert deleted_count == 1
        assert await s3_file_storage.list_keys(user_id=user.id, prefix="") == [f"history/{active_db.id}/archive.zip"]

    async def test__no_upload(self, uow: UnitOfWorkPort, file_storage: LocalFileStorage) -> None:
        assert await purge_history_uploads(timedelta(hours=1), uow=uow, file_storage=file_storage) == 0

    async def test__no_job_id(
        self,
        user: User,
        uow: UnitOfWorkPort,
        file_storage: LocalFileStorage,
        file_storage_dir: Path,
    ) -> None:
        await file_storage.put(user_id=user.id, key="history/no-job-id/a.json", content=b"[]")
        two_hours_ago = (datetime.now(UTC) - timedelta(hours=2)).timestamp()
        os.utime(file_storage_dir / str(user.id) / "history" / "no-job-id" / "a.json", (two_hours_ago,) * 2)

        deleted_count = await purge_history_uploads(timedelta(hours=1), uow=uow, file_storage=file_storage)

        assert deleted_count == 1
