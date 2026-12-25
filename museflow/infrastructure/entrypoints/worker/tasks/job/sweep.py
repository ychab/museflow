import logging
from datetime import timedelta
from typing import Final

from museflow.application.use_cases.job_purge import purge_jobs
from museflow.application.use_cases.job_stalled_fail import fail_stalled_jobs
from museflow.application.use_cases.track_history_upload_purge import purge_history_uploads
from museflow.application.use_cases.user_email_token_purge import purge_email_tokens
from museflow.infrastructure.entrypoints.worker.dependencies import get_wiring
from museflow.infrastructure.entrypoints.worker.dependencies import run_task
from museflow.infrastructure.entrypoints.worker.main import celery_app
from museflow.infrastructure.observability.telemetry.metrics.job import JobMetrics
from museflow.infrastructure.settings.app import app_settings

logger = logging.getLogger(__name__)

# A request stores its upload, then commits its job a second later: in between, the upload has no job yet. One hour
# covers that window many times over. A constant, not a setting: the value follows from this code, not from how the
# app is run, and no other setting changes it (an active job's upload is kept, however old)
_UPLOAD_ORPHAN_AFTER: Final[timedelta] = timedelta(hours=1)


@celery_app.task(name="job.sweep")
def job_sweep_task() -> None:
    run_task(job_sweep_work())


async def job_sweep_work() -> None:
    """Fails the stalled jobs, then deletes the old ended ones and the uploads no job will import, and the expired
    links of the emails: the one place that cleans up on a schedule.

    Run by Celery beat, every `WORKER_SWEEP_INTERVAL`: a round that fails is the next one's to do.
    """
    wiring = get_wiring()
    uow = wiring.build_unit_of_work()

    failed = await fail_stalled_jobs(
        app_settings.WORKER_JOB_STALLED_AFTER,
        uow=uow,
        push_sender=wiring.build_push_sender(),
    )

    for job in failed:
        JobMetrics.record_ended(job)

    deleted_count = await purge_jobs(app_settings.WORKER_JOB_RETENTION, uow=uow)
    email_tokens_count = await purge_email_tokens(uow=uow)
    # Last: a storage that does not answer ends the round, and holds back none of the rest
    files_count = await purge_history_uploads(_UPLOAD_ORPHAN_AFTER, uow=uow, file_storage=wiring.build_file_storage())

    logger.info(
        f"Swept: {len(failed)} stalled job(s) failed, {deleted_count} old deleted, {files_count} orphan file(s) "
        f"deleted, {email_tokens_count} expired email link(s) deleted",
        extra={
            "failed_count": len(failed),
            "deleted_count": deleted_count,
            "files_count": files_count,
            "email_tokens_count": email_tokens_count,
        },
    )
