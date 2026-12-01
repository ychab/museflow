import uuid

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.exceptions import UserEmailAlreadyExistsError


async def update_user(
    user: User,
    user_in: UserUpdateInput,
    keep_session_id: uuid.UUID | None,
    uow: UnitOfWorkPort,
    password_hasher: PasswordHasherPort,
) -> User:
    """Updates an existing user's email or password.

    A new password ends the user's other sessions, in the same transaction: a password changed because it leaked
    must log out whoever used it. The email changes nothing to the sessions.

    Args:
        user: The `User` entity to be updated.
        user_in: The data for the user update.
        keep_session_id: The session asking the change, kept on a new password. None (an admin, from the CLI) ends
            them all.
        uow: The unit of work giving access to the user and session repositories.
        password_hasher: The password hasher.

    Returns:
        The updated `User` entity.

    Raises:
        UserEmailAlreadyExistsError: If the new email is already registered by another user.
    """
    if user_in.email and user_in.email != user.email:
        async with uow:
            existing = await uow.users.get_by_email(user_in.email)
        if existing:
            raise UserEmailAlreadyExistsError()

    hashed_password = await password_hasher.hash(user_in.password) if user_in.password else None

    async with uow:
        updated_user = await uow.users.update(user.id, user_in, hashed_password)
        if hashed_password:
            await uow.user_sessions.purge(user.id, keep_session_id=keep_session_id)

    return updated_user
