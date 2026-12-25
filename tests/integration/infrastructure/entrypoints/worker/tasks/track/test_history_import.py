import tempfile
import uuid
from pathlib import Path
from typing import Final

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest
from kombu import Queue

from museflow.application.inputs.history import ImportStreamingHistoryJobInput
from museflow.application.ports.cache import JobProgressCachePort
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobStatus
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import ArchiveTooLargeError
from museflow.domain.exceptions import StreamingHistoryFilesNotFoundError
from museflow.domain.exceptions import StreamingHistoryTooLargeError
from museflow.domain.value_objects.job import JobProgress
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.adapters.storage.s3 import S3FileStorage
from museflow.infrastructure.entrypoints.worker.tasks.track.history_import import track_history_import_task
from museflow.infrastructure.entrypoints.worker.tasks.track.history_import import track_history_import_work
from museflow.infrastructure.resources.s3 import create_s3_store_from_settings
from museflow.infrastructure.settings.app import app_settings

from tests import ASSETS_DIR
from tests.integration.factories.models.job import JobModelFactory
from tests.integration.infrastructure.entrypoints.worker.celery_worker import CeleryWorker
from tests.integration.infrastructure.entrypoints.worker.conftest import EnrichmentWaiter
from tests.integration.infrastructure.entrypoints.worker.conftest import JobWaiter

SAMPLES_DIR: Final[Path] = ASSETS_DIR / "history" / "spotify" / "samples"
SAMPLE_2017: Final[bytes] = (SAMPLES_DIR / "Streaming_History_Audio_2017_2018.json").read_bytes()
SAMPLE_2023: Final[bytes] = (SAMPLES_DIR / "Streaming_History_Audio_2023_2024.json").read_bytes()


@pytest.fixture
async def job(user: User, zip_archive: bytes, file_storage: LocalFileStorage) -> Job:
    """The archive stored and its job recorded, as the API does."""
    job_in = ImportStreamingHistoryJobInput(
        prefix=f"history/{uuid.uuid4()}",
        provider=MusicProvider.SPOTIFY,
        min_ms_played=30_000,
    )
    await file_storage.put(user_id=user.id, key=job_in.archive_key, content=zip_archive)
    job_db = await JobModelFactory.create_async(user_id=user.id, input=job_in.model_dump(mode="json"))
    return job_db.to_entity()


# The enrichment an import queues runs on the same worker
@pytest.mark.wiremock("openrouter")
class TestTrackHistoryImportTask:
    @pytest.fixture
    def worker_file_storage(self, monkeypatch: pytest.MonkeyPatch) -> S3FileStorage:
        """The bucket a worker started after it reads: the whole one, where the test has a user of its own."""
        monkeypatch.setenv("MUSEFLOW_FILE_STORAGE", "s3")
        return S3FileStorage(create_s3_store_from_settings())

    async def test__nominal(
        self,
        worker: CeleryWorker,
        async_session_trans: AsyncSession,
        file_storage: LocalFileStorage,
        job: Job,
        wait_for_job: JobWaiter,
        wait_for_enrichment: EnrichmentWaiter,
    ) -> None:
        track_history_import_task.apply_async(args=(str(job.id), str(job.user_id)), task_id=str(job.id))

        job_db = await wait_for_job(job.id, JobStatus.DONE)

        # The sample files, nested in a folder of the archive: 6 plays read, 2 too short
        assert job_db.result == {
            "items_read": 6,
            "items_skipped_no_timestamp": 0,
            "items_skipped_short_play": 0,
            "items_skipped_no_track_id": 0,
            "unique_track_ids": 4,
            "tracks_already_known": 0,
            "plays_total": 4,
            "plays_created": 4,
            "skips_total": 2,
            "skips_created": 2,
            "tracks_created": 4,
            "tracks_purged": 0,
        }
        assert await async_session_trans.scalar(select(func.count()).select_from(UserTrackModel)) == 4
        assert await file_storage.list_keys(user_id=job_db.user_id, prefix="history") == []

        # Its tracks enriched right after: the stub tags the first one
        await wait_for_enrichment()
        stmt = select(TrackModel.genres).where(TrackModel.genres != [])
        assert (await async_session_trans.execute(stmt)).scalar_one() == ["folk", "indie-folk"]

    # Before the worker, which starts with the environment it sets
    @pytest.mark.usefixtures("worker_file_storage", "worker")
    async def test__s3(
        self,
        worker_file_storage: S3FileStorage,
        zip_archive: bytes,
        job: Job,
        wait_for_job: JobWaiter,
        wait_for_enrichment: EnrichmentWaiter,
    ) -> None:
        archive_key = ImportStreamingHistoryJobInput.model_validate(job.input).archive_key
        await worker_file_storage.put(user_id=job.user_id, key=archive_key, content=zip_archive)

        track_history_import_task.apply_async(args=(str(job.id), str(job.user_id)), task_id=str(job.id))

        job_db = await wait_for_job(job.id, JobStatus.DONE)
        await wait_for_enrichment()
        assert job_db.result is not None
        assert job_db.result["tracks_created"] == 4
        assert await worker_file_storage.list_keys(user_id=job.user_id, prefix="") == []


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
                "../../../../../Streaming_History_Audio_2017_2018.json": SAMPLE_2017,
                "/etc/Streaming_History_Audio_2023_2024.json": SAMPLE_2023,
            }
        ],
        indirect=True,
    )
    async def test__path_traversal__file_name_only(
        self,
        job: Job,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

        report = await track_history_import_work(job)

        # Imported under their name alone: nothing written out of the scratch storage, which is deleted
        assert report.tracks_created == 4
        assert list(tmp_path.rglob("Streaming_History_Audio_*")) == []

    async def test__progress(self, job: Job, job_progress_cache: JobProgressCachePort) -> None:
        await track_history_import_work(job)

        # The last step stays: every track saved
        progress = (await job_progress_cache.get_many([job.id]))[job.id]
        assert progress == JobProgress(step=ProgressStep.HISTORY_SAVE, done=progress.total, total=progress.total)
        assert progress.total

    async def test__enrichment_queued(self, job: Job, batch_queue: Queue) -> None:
        await track_history_import_work(job)

        message = batch_queue.get(no_ack=True)
        assert message is not None
        assert message.headers["task"] == "track.enrich"
        args, kwargs, _ = message.decode()
        assert args == [str(job.user_id)]
        assert kwargs == {"playlist_id": None, "limit": 10_000}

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
    async def test__same_name__both_kept(self, job: Job) -> None:
        report = await track_history_import_work(job)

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
        job: Job,
    ) -> None:
        assert len(zip_archive) < 100 * 1024

        with pytest.raises(ArchiveTooLargeError):
            await track_history_import_work(job)

        assert await async_session_db.scalar(select(func.count()).select_from(UserTrackModel)) == 0
        assert await file_storage.list_keys(user_id=job.user_id, prefix="history") == []

    async def test__too_many_entries__raised(
        self,
        async_session_db: AsyncSession,
        file_storage: LocalFileStorage,
        job: Job,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "HISTORY_IMPORT_MAX_ENTRIES", 5)

        # The sample files hold 6 plays and skips
        with pytest.raises(StreamingHistoryTooLargeError):
            await track_history_import_work(job)

        assert await async_session_db.scalar(select(func.count()).select_from(UserTrackModel)) == 0
        assert await file_storage.list_keys(user_id=job.user_id, prefix="history") == []

    @pytest.mark.parametrize("zip_archive", [{"Spotify Account Data/Userdata.json": b"{}"}], indirect=True)
    async def test__no_history_file__raised(self, file_storage: LocalFileStorage, job: Job) -> None:
        with pytest.raises(StreamingHistoryFilesNotFoundError):
            await track_history_import_work(job)

        assert await file_storage.list_keys(user_id=job.user_id, prefix="history") == []
