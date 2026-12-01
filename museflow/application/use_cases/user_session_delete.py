import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort


async def delete_user_session(session_id: uuid.UUID, uow: UnitOfWorkPort) -> None:
    """Ends a session (a logout): its access tokens are refused from the next request, its refresh token at once.

    Args:
        session_id: The ID of the session to end.
        uow: The unit of work giving access to the session repository.
    """
    async with uow:
        await uow.user_sessions.delete(session_id)
