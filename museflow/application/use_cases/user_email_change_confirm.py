import logging

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.exceptions import EmailSendError
from museflow.domain.exceptions import EmailTokenInvalidError
from museflow.domain.exceptions import UserInactiveError

logger = logging.getLogger(__name__)


async def confirm_user_email_change(
    token: str,
    uow: UnitOfWorkPort,
    email_token_manager: EmailTokenManagerPort,
    notifier: UserNotifierPort,
) -> User:
    """Makes the link's address the email of the account that asked for it, and tells its former address.

    No login: the link often opens on another device. The sessions go on, as the password did not change.

    Args:
        token: The secret of the link.
        uow: The unit of work giving access to the user and email token repositories.
        email_token_manager: Hashes the link's secret.
        notifier: Tells the former address that the email changed.

    Returns:
        The updated user.

    Raises:
        EmailTokenInvalidError: If the link is unknown, already used or expired, or its account is gone.
        UserInactiveError: If the account was deactivated since the link was sent: its email stays, the link is used
            up all the same.
        UserEmailAlreadyExistsError: If the address got an account since the link was sent, which only the owner of
            its mailbox sees: the link is used up all the same.
    """
    async with uow:
        email_token = await uow.email_tokens.consume(EmailTokenPurpose.EMAIL_CHANGE, email_token_manager.hash(token))
        user = (
            await uow.users.get_by_id(email_token.user_id)
            if email_token is not None and email_token.user_id is not None
            else None
        )

    if email_token is None or email_token.is_expired() or user is None:
        raise EmailTokenInvalidError()
    if not user.is_active:
        raise UserInactiveError()

    async with uow:
        updated_user = await uow.users.update(user.id, UserUpdateInput(email=email_token.email))
        # A reset link sent to the former address would open the account of whoever registers it next
        await uow.email_tokens.delete(EmailTokenPurpose.PASSWORD_RESET, user.email)

    # A notice only: the email changed whatever, and an error would tell the user it did not
    try:
        await notifier.send_email_change_notice(user.email)
    except EmailSendError:
        logger.warning(
            f"Email change notice of user {user.id} not sent",
            exc_info=True,
            extra={"user_id": str(user.id)},
        )

    return updated_user
