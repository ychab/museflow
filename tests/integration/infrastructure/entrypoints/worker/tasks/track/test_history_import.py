import uuid
from pathlib import Path
from typing import Final

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.history import ImportStreamingHistoryJobInput
from museflow.domain.entities.user import User
from museflow.domain.enums import JobStatus
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import ArchiveTooLargeError
from museflow.domain.exceptions import StreamingHistoryFilesNotFoundError
from museflow.infrastructure.adapters.database.models import JobModel
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.worker.tasks.track.history_import import track_history_import_task
from museflow.infrastructure.entrypoints.worker.tasks.track.history_import import track_history_import_work

from tests import ASSETS_DIR
from tests.integration.factories.models.job import JobModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker
from tests.integration.infrastructure.entrypoints.worker.conftest import JobWaiter

SAMPLES_DIR: Final[Path] = ASSETS_DIR / "history" / "spotify" / "samples"
SAMPLE_2017: Final[bytes] = (SAMPLES_DIR / "Streaming_History_Audio_2017_2018.json").read_bytes()
SAMPLE_2023: Final[bytes] = (SAMPLES_DIR / "Streaming_History_Audio_2023_2024.json").read_bytes()


@pytest.fixture
async def job_db(user: User, zip_archive: bytes, file_storage: LocalFileStorage) -> JobModel:
    """The archive stored and its job recorded, as the API does."""
    job_in = ImportStreamingHistoryJobInput(
        prefix=f"history/{uuid.uuid4()}",
        provider=MusicProvider.SPOTIFY,
        min_ms_played=30_000,
    )
    await file_storage.put(user_id=user.id, key=job_in.archive_key, content=zip_archive)
    return await JobModelFactory.create_async(user_id=user.id, input=job_in.model_dump(mode="json"))


class TestTrackHistoryImportTask:
    async def test__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        file_storage: LocalFileStorage,
        job_db: JobModel,
        wait_for_job: JobWaiter,
    ) -> None:
        track_history_import_task.apply_async(args=(str(job_db.id), str(job_db.user_id)), task_id=str(job_db.id))

        job_db = await wait_for_job(job_db.id, JobStatus.DONE)

        # The sample files, nested in a folder of the archive: 6 plays read, 2 too short
        assert job_db.result == {
            "items_read": 6,
            "items_skipped_no_timestamp": 0,
            "items_skipped_short_play": 2,
            "items_skipped_no_track_id": 0,
            "unique_track_ids": 4,
            "tracks_already_known": 0,
            "plays_total": 4,
            "plays_created": 4,
            "tracks_created": 4,
            "tracks_purged": 0,
        }
        assert await async_session_trans.scalar(select(func.count()).select_from(TrackModel)) == 4
        assert await file_storage.list_keys(user_id=job_db.user_id, prefix="history") == []


@pytest.mark.usefixtures("worker_wiring")
class TestTrackHistoryImportWork:
    @pytest.fixture
    def small_extraction_caps(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Caps small enough for a test's zip bomb to stay small."""
        monkeypatch.setattr(app_settings, "HISTORY_EXTRACTED_FILE_MAX_SIZE_MB", 1)
        monkeypatch.setattr(app_settings, "HISTORY_EXTRACTED_TOTAL_MAX_SIZE_MB", 2)

    @pytest.mark.parametrize(
        "zip_archive",
        [
            {
                "../../../../Streaming_History_Audio_2017_2018.json": SAMPLE_2017,
                "/etc/Streaming_History_Audio_2023_2024.json": SAMPLE_2023,
            }
        ],
        indirect=True,
    )
    async def test__path_traversal__file_name_only(
        self,
        file_storage_dir: Path,
        job_db: JobModel,
    ) -> None:
        report = await track_history_import_work(job_db.to_entity())

        # Imported under their name alone: nothing written out of the user's storage
        assert report.tracks_created == 4
        assert [path.name for path in file_storage_dir.parent.rglob("Streaming_History_Audio_*")] == []

    @pytest.mark.parametrize(
        "zip_archive",
        [
            {
                "first/Streaming_History_Audio_2017_2018.json": SAMPLE_2017,
                "second/Streaming_History_Audio_2017_2018.json": SAMPLE_2017,
            }
        ],
        indirect=True,
    )
    async def test__same_name__both_kept(self, job_db: JobModel) -> None:
        report = await track_history_import_work(job_db.to_entity())

        # Both files read, their plays saved once
        assert (report.items_read, report.plays_created) == (6, 2)

    @pytest.mark.usefixtures("small_extraction_caps")
    @pytest.mark.parametrize(
        "zip_archive",
        # 3 MB of zeros compress to a few KB: over the 1 MB a file may extract here
        [{"Streaming_History_Audio_bomb.json": b"0" * 3 * 1024 * 1024}],
        indirect=True,
    )
    async def test__zip_bomb__raised(
        self,
        zip_archive: bytes,
        async_session_db: AsyncSession,
        file_storage: LocalFileStorage,
        job_db: JobModel,
    ) -> None:
        assert len(zip_archive) < 100 * 1024

        with pytest.raises(ArchiveTooLargeError):
            await track_history_import_work(job_db.to_entity())

        assert await async_session_db.scalar(select(func.count()).select_from(TrackModel)) == 0
        assert await file_storage.list_keys(user_id=job_db.user_id, prefix="history") == []

    @pytest.mark.parametrize("zip_archive", [{"Spotify Account Data/Userdata.json": b"{}"}], indirect=True)
    async def test__no_history_file__raised(self, file_storage: LocalFileStorage, job_db: JobModel) -> None:
        with pytest.raises(StreamingHistoryFilesNotFoundError):
            await track_history_import_work(job_db.to_entity())

        assert await file_storage.list_keys(user_id=job_db.user_id, prefix="history") == []
