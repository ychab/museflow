import logging
import uuid
from dataclasses import replace

from museflow.application.ports.cache import JobProgressCachePort
from museflow.domain.entities.job import Job
from museflow.domain.enums import JobStatus
from museflow.domain.exceptions import CacheUnavailableError

logger = logging.getLogger(__name__)


class JobProgressService:
    """The progress of the jobs, never worth failing a job or its read: a cache that cannot answer leaves it out."""

    def __init__(self, cache: JobProgressCachePort) -> None:
        self._cache = cache

    async def fill(self, jobs: list[Job]) -> list[Job]:
        """Returns the jobs, the running ones with their progress when it is known."""
        # The status decides: the progress of an ended job may outlive it in the cache
        running_ids = [job.id for job in jobs if job.status == JobStatus.RUNNING]
        if not running_ids:
            return jobs

        try:
            progress = await self._cache.get_many(running_ids)
        except CacheUnavailableError as e:
            logger.warning(f"Progress of {len(running_ids)} job(s) left out: {e}")
            return jobs

        return [replace(job, progress=progress.get(job.id)) for job in jobs]

    async def clear(self, job_id: uuid.UUID) -> None:
        """Forgets the step an earlier attempt of the job stopped at."""
        try:
            await self._cache.delete(job_id)
        except CacheUnavailableError as e:
            # Accepted risk: the old step shows until the next one is published, or until it expires
            logger.warning(f"Job {job_id}: progress of its last attempt not cleared: {e}")
