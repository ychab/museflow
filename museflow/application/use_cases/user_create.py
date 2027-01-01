from museflow.application.inputs.user import UserCreateInput
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.exceptions import UserAlreadyExistsError


async def create_user(
    user_in: UserCreateInput,
    uow: UnitOfWorkPort,
    password_hasher: PasswordHasherPort,
) -> User:
    """Creates a new user.

    Raises:
        UserAlreadyExistsError: If a user with the same email already exists.
    """
    async with uow:
        existing_user = await uow.users.get_by_email(user_in.email)

    if existing_user:
        raise UserAlreadyExistsError("Email already registered")

    # Hashing is slow on purpose: keep it out of the block.
    hashed_password = await password_hasher.hash(user_in.password) if user_in.password else None

    async with uow:
        return await uow.users.create(user_in, hashed_password=hashed_password)
