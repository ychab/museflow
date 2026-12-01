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

from tests.integration.factories.models.job import JobModelFactory


class TestPurgeHistoryUploads:
    def _age(self, folder: Path, hours: int) -> None:
        timestamp = (datetime.now(UTC) - timedelta(hours=hours)).timestamp()
        for path in [folder, *folder.rglob("*")]:
            os.utime(path, (timestamp, timestamp))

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
        for name in (active_db.id, failed_db.id, unknown_id, "cli-batch"):
            await file_storage.put(user_id=user.id, key=f"history/{name}/archive.zip", content=b"zip")
            self._age(file_storage_dir / str(user.id) / "history" / str(name), hours=2)
        await file_storage.put(user_id=user.id, key=f"history/{uuid.uuid4()}/archive.zip", content=b"zip")

        deleted_count = await purge_history_uploads(timedelta(hours=1), uow=uow, file_storage=file_storage)

        # The active job's upload and the recent one stay; the failed job's, the unknown job's and the CLI's go
        assert deleted_count == 3
        assert len(await file_storage.list_keys(user_id=user.id, prefix="history")) == 2
        assert await file_storage.list_keys(user_id=user.id, prefix=f"history/{active_db.id}") == [
            f"history/{active_db.id}/archive.zip"
        ]

    async def test__no_upload(self, uow: UnitOfWorkPort, file_storage: LocalFileStorage) -> None:
        assert await purge_history_uploads(timedelta(hours=1), uow=uow, file_storage=file_storage) == 0

    async def test__no_job_id(
        self,
        user: User,
        uow: UnitOfWorkPort,
        file_storage: LocalFileStorage,
        file_storage_dir: Path,
    ) -> None:
        await file_storage.put(user_id=user.id, key="history/cli-batch/a.json", content=b"[]")
        self._age(file_storage_dir / str(user.id) / "history" / "cli-batch", hours=2)

        deleted_count = await purge_history_uploads(timedelta(hours=1), uow=uow, file_storage=file_storage)

        assert deleted_count == 1
