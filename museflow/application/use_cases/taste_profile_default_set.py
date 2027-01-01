import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.exceptions import TasteProfileNotFoundError


async def set_taste_profile_default(
    user_id: uuid.UUID,
    name: str,
    uow: UnitOfWorkPort,
) -> None:
    """Makes the profile the one that guides a discovery naming none. It may still be building.

    Raises:
        TasteProfileNotFoundError: If the user has no profile of that name: the default stays as it was.
    """
    async with uow:
        # Raised inside the block: the rollback gives the flag back to the former default
        if not await uow.taste_profiles.set_default(user_id=user_id, name=name):
            raise TasteProfileNotFoundError()
