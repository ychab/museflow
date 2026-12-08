from museflow.application.ports.unit_of_work import UnitOfWorkPort


async def purge_email_tokens(uow: UnitOfWorkPort) -> int:
    """Deletes the expired links of every address: the address of a registration never confirmed goes with them.

    Returns:
        How many were deleted.
    """
    async with uow:
        return await uow.email_tokens.purge_expired()
