import uuid

from fastapi import APIRouter
from fastapi import Response
from fastapi import status

from museflow.application.use_cases.job_get import get_job
from museflow.application.use_cases.job_list import get_jobs
from museflow.infrastructure.entrypoints.api.const import JOB_RETRY_AFTER_HEADER
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import JobProgressCacheDep
from museflow.infrastructure.entrypoints.api.dependencies import PageParamsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.schemas.common import PageResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import JobResponseAdapter
from museflow.infrastructure.entrypoints.api.v1.utils import set_job_retry_after

router = APIRouter()


@router.get("", name="job_list")
async def list_jobs(
    *,
    page_params: PageParamsDep,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    job_progress_cache: JobProgressCacheDep,
) -> PageResponse[JobResponse]:
    """The user's background jobs, the newest first."""
    page = await get_jobs(
        user=current_user,
        uow=uow,
        job_progress_cache=job_progress_cache,
        limit=page_params.limit,
        offset=page_params.offset,
    )
    return PageResponse[JobResponse].model_validate(page)


@router.get(
    "/{job_id}",
    name="job_get",
    responses={
        status.HTTP_200_OK: {"description": "The job", "headers": {"Retry-After": JOB_RETRY_AFTER_HEADER}},
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such job"},
    },
)
async def view_job(
    job_id: uuid.UUID,
    response: Response,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
    job_progress_cache: JobProgressCacheDep,
) -> JobResponse:
    """A background job, polled at the pace of its `Retry-After` until it is done or failed: another user's job is a
    404, as an unknown one."""
    job = await get_job(user=current_user, job_id=job_id, uow=uow, job_progress_cache=job_progress_cache)

    set_job_retry_after(response, job)
    return JobResponseAdapter.validate_python(job, from_attributes=True)
