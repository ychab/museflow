from fastapi import Response

from museflow.domain.entities.job import Job
from museflow.infrastructure.config.settings.app import app_settings


def set_job_retry_after(response: Response, job: Job) -> None:
    """Tells the client when to poll a job again, as long as it has not ended: every route answering a job sets it."""
    if job.is_active:
        response.headers["Retry-After"] = str(app_settings.JOB_POLL_INTERVAL_SECONDS)
