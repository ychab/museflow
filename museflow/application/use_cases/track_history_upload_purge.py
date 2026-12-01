import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from museflow.application.ports.storage import FileStoragePort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.const import HISTORY_UPLOAD_PREFIX


async def purge_history_uploads(older_than: timedelta, uow: UnitOfWorkPort, file_storage: FileStoragePort) -> int:
    """Deletes the uploaded streaming histories that no active job will import, of every user.

    An upload waits under its job's prefix (`history/<job_id>`): it is an orphan when its job is unknown (the API died
    between storing it and committing the job) or ended (failed after its last try). Only those untouched for
    `older_than`: a request stores its upload before it commits its job.

    Accepted risk: a CLI import (`history/<random id>`, no job) running longer than `older_than` loses its files.

    Returns:
        How many files were deleted.
    """
    uploads = await file_storage.list_prefixes(HISTORY_UPLOAD_PREFIX, modified_before=datetime.now(UTC) - older_than)
    if not uploads:
        return 0

    job_ids = {upload.prefix: _parse_job_id(upload.prefix) for upload in uploads}
    known_ids = [job_id for job_id in job_ids.values() if job_id is not None]

    async with uow:
        active_ids = await uow.jobs.get_active_ids(known_ids) if known_ids else set()

    deleted_count = 0
    for upload in uploads:
        if job_ids[upload.prefix] not in active_ids:
            deleted_count += await file_storage.delete(user_id=upload.user_id, prefix=upload.prefix)

    return deleted_count


def _parse_job_id(prefix: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(prefix.rpartition("/")[2])
    except ValueError:
        return None
