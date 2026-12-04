import uuid

from fastapi import APIRouter
from fastapi import Response

from museflow.application.use_cases.job_get import get_job
from museflow.application.use_cases.job_list import get_jobs
from museflow.domain.entities.job import Job
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import PageParamsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.v1.schemas.common import PageResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponseAdapter

router = APIRouter()


@router.get("", name="job_list")
async def list_jobs(
    *,
    page_params: PageParamsDep,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PageResponse[JobResponse]:
    """The user's background jobs, the newest first."""
    page = await get_jobs(user=current_user, uow=uow, limit=page_params.limit, offset=page_params.offset)
    return PageResponse[JobResponse].model_validate(page)


@router.get("/{job_id}", name="job_get")
async def view_job(
    job_id: uuid.UUID,
    response: Response,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> JobResponse:
    """A background job, polled at the pace of its `Retry-After` until it is done or failed: another user's job is a
    404, as an unknown one."""
    job = await get_job(user=current_user, job_id=job_id, uow=uow)

    set_job_retry_after(response, job)
    return JobResponseAdapter.validate_python(job, from_attributes=True)


def set_job_retry_after(response: Response, job: Job) -> None:
    """Tells the client when to poll a job again, as long as it has not ended: the routes queuing one answer it too."""
    if job.is_active:
        response.headers["Retry-After"] = str(app_settings.JOB_POLL_INTERVAL_SECONDS)
