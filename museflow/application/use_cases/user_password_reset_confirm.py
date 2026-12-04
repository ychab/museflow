import logging

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.exceptions import EmailSendError
from museflow.domain.exceptions import EmailTokenInvalidError
from museflow.domain.exceptions import UserInactiveError

logger = logging.getLogger(__name__)


async def confirm_user_password_reset(
    token: str,
    password: str,
    uow: UnitOfWorkPort,
    password_hasher: PasswordHasherPort,
    email_token_manager: EmailTokenManagerPort,
    notifier: UserNotifierPort,
) -> User:
    """Sets the password the owner of the link's address chooses, and ends every session of the account.

    The link is used up first: a wrong one costs one indexed query, never the slow hash of the password. The account
    is found by the address the link was sent to: a link sent before the account was deleted, or before its email
    changed, opens nothing.

    Args:
        token: The secret of the link.
        password: The new password, validated.
        uow: The unit of work giving access to the user, session and email token repositories.
        password_hasher: The password hasher.
        email_token_manager: Hashes the link's secret.
        notifier: Tells the owner that the password changed.

    Returns:
        The updated user.

    Raises:
        EmailTokenInvalidError: If the link is unknown, already used or expired, or its address has no account anymore.
        UserInactiveError: If the account is inactive: its password changed, but no session opens, as for a login.
    """
    async with uow:
        email_token = await uow.email_tokens.consume(
            EmailTokenPurpose.PASSWORD_RESET,
            email_token_manager.hash(token),
        )
        user = await uow.users.get_by_email(email_token.email) if email_token is not None else None

    if email_token is None or email_token.is_expired() or user is None:
        raise EmailTokenInvalidError()

    # Hashing is slow on purpose: keep it out of the block.
    hashed_password = await password_hasher.hash(password)

    # Every session ends, the one asking has none, and a pending email change too: whoever knew the former password
    # is logged out, and loses the address they may have asked for
    async with uow:
        updated_user = await uow.users.update(user.id, UserUpdateInput(password=password), hashed_password)
        await uow.user_sessions.purge(user.id)
        await uow.email_tokens.purge(user.id)

    # A notice only: the password changed whatever, and an error would tell the user it did not
    try:
        await notifier.send_password_change_notice(updated_user.email)
    except EmailSendError:
        logger.warning(
            f"Password change notice of user {user.id} not sent",
            exc_info=True,
            extra={"user_id": str(user.id)},
        )

    if not updated_user.is_active:
        raise UserInactiveError()

    return updated_user
