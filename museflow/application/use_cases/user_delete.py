import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.enums import EmailTokenPurpose


async def delete_user(user_id: uuid.UUID, uow: UnitOfWorkPort) -> None:
    async with uow:
        user = await uow.users.get_by_id(user_id)

        # The user first, then the links, the order of an email change: the reverse one could deadlock with it
        await uow.users.delete(user_id)

        if user is not None:
            # These links hold the address and no user ID: the cascade misses them
            for purpose in (EmailTokenPurpose.PASSWORD_RESET, EmailTokenPurpose.REGISTRATION):
                await uow.email_tokens.delete(purpose, user.email)
