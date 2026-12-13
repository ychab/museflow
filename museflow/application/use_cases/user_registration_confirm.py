from museflow.application.inputs.user import UserCreateInput
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale
from museflow.domain.exceptions import EmailTokenInvalidError


async def confirm_user_registration(
    token: str,
    password: str,
    uow: UnitOfWorkPort,
    password_hasher: PasswordHasherPort,
    email_token_manager: EmailTokenManagerPort,
) -> User:
    """Creates the account of the address a registration link was sent to, with the password its owner chooses.

    The link is used up first: a wrong one costs one indexed query, never the slow hash of the password.

    Raises:
        EmailTokenInvalidError: If the link is unknown, already used or expired.
        UserAlreadyExistsError: If the address got an account since the link was sent (the CLI creates them too):
            the link is used up all the same.
    """
    async with uow:
        email_token = await uow.email_tokens.consume(EmailTokenPurpose.REGISTRATION, email_token_manager.hash(token))

    if email_token is None or email_token.is_expired():
        raise EmailTokenInvalidError()

    # Hashing is slow on purpose: keep it out of the block.
    hashed_password = await password_hasher.hash(password)

    async with uow:
        return await uow.users.create(
            UserCreateInput(email=email_token.email, password=password, locale=email_token.locale or Locale.EN),
            hashed_password=hashed_password,
        )
