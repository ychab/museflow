from datetime import timedelta

from museflow.application.ports.unit_of_work import UnitOfWorkPort


async def purge_jobs(retention: timedelta, uow: UnitOfWorkPort) -> int:
    """Deletes the ended jobs (done, failed) of every user, finished longer than `retention` ago.

    Returns:
        How many were deleted.
    """
    async with uow:
        return await uow.jobs.delete_ended(retention)
