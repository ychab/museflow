from typing import Any
from typing import Final

from fastapi import Response

from museflow.domain.entities.job import Job
from museflow.infrastructure.config.settings.app import app_settings

# The OpenAPI header of every route answering a job
JOB_RETRY_AFTER_HEADER: Final[dict[str, Any]] = {
    "description": "Seconds to wait before polling the job again; absent once it has ended",
    "schema": {"type": "integer"},
}

# The OpenAPI answer of a route that queues a job
JOB_QUEUED_RESPONSE: Final[dict[str, Any]] = {
    "description": "The job is queued",
    "headers": {
        "Location": {"description": "The path of the job, to poll", "schema": {"type": "string"}},
        "Retry-After": JOB_RETRY_AFTER_HEADER,
    },
}


def set_job_retry_after(response: Response, job: Job) -> None:
    """Tells the client when to poll a job again, as long as it has not ended: every route answering a job sets it."""
    if job.is_active:
        response.headers["Retry-After"] = str(app_settings.JOB_POLL_INTERVAL_SECONDS)
