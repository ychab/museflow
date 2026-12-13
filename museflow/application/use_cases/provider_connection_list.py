from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.value_objects.auth import ProviderConnection


async def get_provider_connections(user: User, uow: UnitOfWorkPort) -> list[ProviderConnection]:
    async with uow:
        return await uow.auth_tokens.get_connections(user.id)
