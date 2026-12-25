import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort


async def delete_user_push_subscription(session_id: uuid.UUID, uow: UnitOfWorkPort) -> None:
    async with uow:
        await uow.user_push_subscriptions.delete(session_id)
