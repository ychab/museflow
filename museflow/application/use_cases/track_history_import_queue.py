import logging
import uuid

from museflow.application.inputs.history import ImportStreamingHistoryJobInput
from museflow.application.ports.archive import ArchivePort
from museflow.application.ports.providers.history import ProviderStreamingHistoryPort
from museflow.application.ports.storage import FileStoragePort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.const import HISTORY_UPLOAD_PREFIX
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.enums import JobKind
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import StreamingHistoryFilesNotFoundError

logger = logging.getLogger(__name__)


async def queue_history_import(
    user: User,
    archive: bytes,
    provider: MusicProvider,
    min_ms_played: int,
    purge: bool,
    uow: UnitOfWorkPort,
    file_storage: FileStoragePort,
    archive_reader: ArchivePort,
    streaming_history: ProviderStreamingHistoryPort,
) -> Job:
    """Checks the streaming history export, stores it as is, then records the job that imports it, for a worker to
    run.

    The check extracts nothing: it turns away a wrong file before it is stored, the worker caps the extraction and
    checks the history files again. The archive is stored before the job is recorded: a job never points to a file
    that is not there yet.

    Raises:
        ArchiveInvalidError: If the export is not a readable archive. Nothing is stored.
        ArchiveTooLargeError: If it holds too many entries. Nothing is stored.
        StreamingHistoryFilesNotFoundError: If it holds no streaming history file. Nothing is stored.
        JobAlreadyActiveError: If a history import is already pending or running for the user. The archive is deleted.
    """
    pattern = streaming_history.file_pattern
    if not await archive_reader.check(archive, pattern=pattern):
        raise StreamingHistoryFilesNotFoundError(f"No {pattern} files found in the archive")

    job_id = uuid.uuid4()
    job_in = ImportStreamingHistoryJobInput(
        prefix=f"{HISTORY_UPLOAD_PREFIX}/{job_id}",
        provider=provider,
        min_ms_played=min_ms_played,
        purge=purge,
    )

    await file_storage.put(user_id=user.id, key=job_in.archive_key, content=archive)

    # A process dying before the commit leaves the archive without a job: the sweep deletes it.
    try:
        async with uow:
            job = await uow.jobs.create(
                Job(
                    id=job_id,
                    user_id=user.id,
                    kind=JobKind.TRACK_HISTORY_IMPORT,
                    input=job_in.model_dump(mode="json"),
                )
            )
    except Exception:
        await file_storage.delete(user_id=user.id, prefix=job_in.prefix)
        raise

    logger.info(f"History import queued: job {job.id}", extra={"job_id": str(job.id), "user_id": str(user.id)})
    return job
