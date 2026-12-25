import asyncio
import logging
import uuid
from collections.abc import Callable
from collections.abc import Coroutine
from typing import Any
from typing import ClassVar
from typing import Protocol

from pydantic import TypeAdapter

from celery import Task

from museflow.application.use_cases.job_run import RunJobUseCase
from museflow.domain.entities.job import Job
from museflow.domain.enums import JobErrorCode
from museflow.domain.value_objects.job import JobError
from museflow.infrastructure.entrypoints.worker.const import TRANSIENT_ERRORS
from museflow.infrastructure.entrypoints.worker.dependencies import get_wiring
from museflow.infrastructure.entrypoints.worker.dependencies import run_task
from museflow.infrastructure.entrypoints.worker.errors import to_job_error
from museflow.infrastructure.observability.telemetry.metrics.job import JobMetrics
from museflow.infrastructure.settings.app import app_settings

logger = logging.getLogger(__name__)


class JobReport(Protocol):
    """What a job's work returns: the report of its use case, a dataclass, kept as the job's result (JSON)."""

    __dataclass_fields__: ClassVar[dict[str, Any]]


# What a job task runs once its job started: the use case of its kind, returning its report
type JobWork = Callable[[Job], Coroutine[Any, Any, JobReport | None]]


class JobLost(Exception):
    """The job no longer runs while its attempt works on it: the sweeper failed it, the attempt stops."""


def run_job(task: Task, job_id: str, user_id: str, work: JobWork) -> None:  # type: ignore[type-arg]
    """Runs the work of a job task between the start of its job and its end, done or failed.

    Call it from a bound task (`bind=True`), with the IDs its message carries. A message for a job already running
    resumes it only when it comes back after its attempt died: redelivered (the worker died) or retried (its process
    died). Any other is a duplicate of the relay's, dropped.
    """
    request = task.request
    resumed = bool(request.delivery_info and request.delivery_info.get("redelivered")) or request.retries > 0
    # A transient error is retried until this one, then fails the job as any other error
    last_try = request.retries >= (task.max_retries or 0)

    run_task(_run_job(uuid.UUID(job_id), uuid.UUID(user_id), work, resumed=resumed, last_try=last_try))


async def _run_job(job_id: uuid.UUID, user_id: uuid.UUID, work: JobWork, resumed: bool, last_try: bool) -> None:
    wiring = get_wiring()
    use_case = RunJobUseCase(
        user_id=user_id,
        job_id=job_id,
        uow=wiring.build_unit_of_work(),
        push_sender=wiring.build_push_sender(),
        job_progress_cache=wiring.build_job_progress_cache(),
    )

    job = await use_case.start(resumed=resumed)
    if job is None:
        return

    # Accepted risk: a job whose first message failed before starting it starts on a resumed one, its wait not measured
    if not resumed:
        JobMetrics.record_started(job)

    try:
        result = await _work_with_heartbeat(job, work, use_case)
    except JobLost:
        logger.warning(
            f"Job {job_id} stopped: no longer running, failed by the sweeper", extra={"job_id": str(job_id)}
        )
        return
    except Exception as e:
        if job_error := to_job_error(e):
            if failed_job := await use_case.fail(job_error):
                JobMetrics.record_ended(failed_job)

            # Not raised again: the task ends normally, acknowledged, so Celery logs no traceback and dead-letters
            # nothing
            logger.warning(
                f"Job {job_id} failed: {job_error.code}: {e}",
                extra={"job_id": str(job_id), "error_code": job_error.code},
            )
            return

        transient = isinstance(e, TRANSIENT_ERRORS)
        if transient and not last_try:
            raise

        # A code only: the client may show it, never the message of an unexpected error, which may hold internals. If
        # this write fails too (the database unreachable), or the process dies on every try, its heartbeat stops: the
        # sweeper fails it.
        error_code = JobErrorCode.UNAVAILABLE if transient else JobErrorCode.UNEXPECTED

        if failed_job := await use_case.fail(JobError(code=error_code)):
            JobMetrics.record_ended(failed_job)

        # Celery logs the traceback of the error raised again
        logger.warning(
            f"Job {job_id} failed: {type(e).__name__}", extra={"job_id": str(job_id), "error_code": error_code}
        )
        raise

    # In JSON mode: a report may hold an ID, which JSON has no type for
    job_result = TypeAdapter(type(result)).dump_python(result, mode="json") if result is not None else None
    if done_job := await use_case.finish(job_result):
        JobMetrics.record_ended(done_job)


async def _work_with_heartbeat(job: Job, work: JobWork, use_case: RunJobUseCase) -> JobReport | None:
    """Runs the work with the job's heartbeat beside it, both stopped once either ends.

    Raises:
        JobLost: If a heartbeat found the job no longer running; the work is cancelled.
    """
    work_task = asyncio.create_task(work(job))
    heartbeat_task = asyncio.create_task(_heartbeat(use_case))

    try:
        await asyncio.wait({work_task, heartbeat_task}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        # The heartbeat shares the use case's unit of work: it ends before `finish` or `fail` opens it again
        for running_task in (work_task, heartbeat_task):
            running_task.cancel()
        await asyncio.gather(work_task, heartbeat_task, return_exceptions=True)

    if work_task.cancelled():
        heartbeat_task.result()  # a bug in the heartbeat, raised as the job's error
        raise JobLost()

    return work_task.result()


async def _heartbeat(use_case: RunJobUseCase) -> None:
    """Sends heartbeats until the job no longer runs; one the database misses is skipped, the next one may pass."""
    interval = app_settings.WORKER_JOB_HEARTBEAT_INTERVAL.total_seconds()

    while True:
        await asyncio.sleep(interval)

        try:
            running = await use_case.heartbeat()
        except TRANSIENT_ERRORS:
            logger.warning("Job heartbeat missed, the database is unreachable", exc_info=True)
            continue

        if not running:
            return
