import uuid

from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.job_progress import JobProgressService
from museflow.domain.entities.job import Job
from museflow.domain.entities.user import User
from museflow.domain.exceptions import JobNotFoundError


async def get_job(
    user: User,
    job_id: uuid.UUID,
    uow: UnitOfWorkPort,
    job_progress_cache: JobProgressCachePort,
) -> Job:
    async with uow:
        job = await uow.jobs.get(user.id, job_id)

    if job is None:
        raise JobNotFoundError()

    [job] = await JobProgressService(job_progress_cache).fill([job])
    return job
