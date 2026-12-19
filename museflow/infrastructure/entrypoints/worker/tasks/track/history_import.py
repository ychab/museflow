import logging
from typing import Final

from celery import Task

from museflow.application.inputs.history import ImportStreamingHistoryConfigInput
from museflow.application.inputs.history import ImportStreamingHistoryJobInput
from museflow.application.ports.storage import FileStoragePort
from museflow.application.use_cases.track_history_archive_extract import extract_history_archive
from museflow.application.use_cases.track_history_import import ImportStreamingHistoryReport
from museflow.application.use_cases.track_history_import import ImportStreamingHistoryUseCase
from museflow.application.use_cases.user_get import get_user_by_id
from museflow.domain.entities.job import Job
from museflow.domain.enums import JobKind
from museflow.domain.exceptions import FileStorageUnavailableError
from museflow.infrastructure.adapters.progress.log import LogProgressAdapter
from museflow.infrastructure.entrypoints.worker.const import JOB_TASK_NAMES
from museflow.infrastructure.entrypoints.worker.const import TRANSIENT_ERRORS
from museflow.infrastructure.entrypoints.worker.dependencies import get_wiring
from museflow.infrastructure.entrypoints.worker.jobs import run_job
from museflow.infrastructure.entrypoints.worker.main import celery_app
from museflow.infrastructure.entrypoints.worker.tasks.track.enrich import queue_track_enrichment
from museflow.infrastructure.settings.app import app_settings

logger = logging.getLogger(__name__)

# What an import enriches at most, the most played first: about 1 USD and half an hour
_ENRICH_MAX_TRACKS: Final[int] = 10_000


@celery_app.task(name=JOB_TASK_NAMES[JobKind.TRACK_HISTORY_IMPORT], bind=True)
def track_history_import_task(task: Task[[str, str], None], job_id: str, user_id: str) -> None:
    run_job(task, job_id, user_id, track_history_import_work)


async def track_history_import_work(job: Job) -> ImportStreamingHistoryReport:
    """Extracts the uploaded archive on the worker's disk, imports its files, then deletes the upload.

    A second run (the message redelivered) does it again: the import creates no play twice.
    """
    wiring = get_wiring()
    uow = wiring.build_unit_of_work()
    file_storage = wiring.build_file_storage()
    archive_reader = wiring.build_archive_reader()
    job_in = ImportStreamingHistoryJobInput.model_validate(job.input)
    streaming_history = wiring.build_streaming_history(job_in.provider)

    config = ImportStreamingHistoryConfigInput(
        prefix=job_in.prefix,
        max_entries=app_settings.HISTORY_IMPORT_MAX_ENTRIES,
        min_ms_played=job_in.min_ms_played,
        purge=job_in.purge,
    )

    try:
        user = await get_user_by_id(job.user_id, uow=uow)
        archive = await file_storage.get(user_id=job.user_id, key=job_in.archive_key)

        # Never back to the storage, which may be a remote one: only this process reads the extracted files
        with wiring.build_scratch_file_storage() as scratch_storage:
            files_count = await extract_history_archive(
                user=user,
                archive=archive,
                prefix=job_in.prefix,
                file_storage=scratch_storage,
                archive_reader=archive_reader,
                streaming_history=streaming_history,
            )
            logger.info(
                f"Job {job.id}: archive extracted, {files_count} file(s)",
                extra={"job_id": str(job.id), "files_count": files_count},
            )

            use_case = ImportStreamingHistoryUseCase(
                provider=job_in.provider,
                uow=uow,
                streaming_history=streaming_history,
                file_storage=scratch_storage,
                progress=LogProgressAdapter(),
            )
            report = await use_case.import_history(user=user, config=config)
    except TRANSIENT_ERRORS:
        # Kept for the next try; after the last one, the job fails with its upload left: the sweep deletes it.
        raise
    except Exception:
        await _delete_upload(job, prefix=job_in.prefix, file_storage=file_storage)
        raise

    await queue_track_enrichment(user_id=job.user_id, limit=_ENRICH_MAX_TRACKS)
    await _delete_upload(job, prefix=job_in.prefix, file_storage=file_storage)
    return report


async def _delete_upload(job: Job, prefix: str, file_storage: FileStoragePort) -> None:
    try:
        await file_storage.delete(user_id=job.user_id, prefix=prefix)
    except FileStorageUnavailableError:
        # The job's outcome is known: a retry would import it all again only to delete what the sweep deletes anyway
        logger.warning(
            f"Job {job.id}: upload left for the sweep, the storage is unavailable", extra={"job_id": str(job.id)}
        )
