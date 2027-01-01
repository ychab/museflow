import logging
import uuid

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.const import CLIENT_SETTINGS_MAX
from museflow.domain.entities.user import User
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.exceptions import EmailSendError
from museflow.domain.exceptions import UserClientSettingsLimitError
from museflow.domain.exceptions import UserEmailAlreadyExistsError

logger = logging.getLogger(__name__)


async def update_user(
    user: User,
    user_in: UserUpdateInput,
    keep_session_id: uuid.UUID | None,
    uow: UnitOfWorkPort,
    password_hasher: PasswordHasherPort,
    notifier: UserNotifierPort,
) -> User:
    """Updates an existing user's email, password, locale or client settings.

    A new password ends the user's other sessions and its pending reset link, in the same transaction: a password
    changed because it leaked must log out whoever used it, and the owner of the account is told, should someone else
    have changed it. The email changes nothing to the sessions. Either ends a pending email change and reset link:
    whoever knew the former password may have asked the change, and an admin's email would be replaced once its link
    is opened. A new email also unlinks the accounts of the identity providers. The locale and the client settings
    guard nothing: they end no link.

    Args:
        keep_session_id: The session asking the change, kept on a new password. None (an admin, from the CLI) ends
            them all.

    Raises:
        UserEmailAlreadyExistsError: If the new email is already registered by another user.
        UserClientSettingsLimitError: If the client settings, once merged, are too many: nothing is updated.
    """
    is_email_changed = user_in.email is not None and user_in.email != user.email

    if user_in.email and is_email_changed:
        async with uow:
            existing = await uow.users.get_by_email(user_in.email)
        if existing:
            raise UserEmailAlreadyExistsError()

    hashed_password = await password_hasher.hash(user_in.password) if user_in.password else None

    async with uow:
        updated_user = await uow.users.update(user.id, user_in, hashed_password)

        # Once merged, as the input bounds one patch, not the total: the error rolls the update back
        if user_in.client_settings and len(updated_user.client_settings) > CLIENT_SETTINGS_MAX:
            raise UserClientSettingsLimitError()

        if user_in.email or hashed_password:
            await uow.email_tokens.purge(user.id)
            # A reset link read by someone else would take the account back from the new password, or, sent to the
            # former address, open the account of whoever registers it next
            await uow.email_tokens.delete(EmailTokenPurpose.PASSWORD_RESET, user.email)
        if is_email_changed:
            # Linked for the former address, whose owner may be someone else: they would still log in
            await uow.user_identities.purge(user.id)
        if hashed_password:
            await uow.user_sessions.purge(user.id, keep_session_id=keep_session_id)

    if hashed_password:
        # A notice only: the password changed whatever, and an error would tell the user it did not
        try:
            await notifier.send_password_change_notice(updated_user.email, updated_user.locale)
        except EmailSendError:
            logger.warning(
                f"Password change notice of user {user.id} not sent",
                exc_info=True,
                extra={"user_id": str(user.id)},
            )

    return updated_user
