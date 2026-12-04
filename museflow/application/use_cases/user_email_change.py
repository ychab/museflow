import logging
from datetime import UTC
from datetime import datetime

from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.types import RateLimits

logger = logging.getLogger(__name__)


async def change_user_email(
    user: User,
    new_email: str,
    limits: RateLimits,
    uow: UnitOfWorkPort,
    rate_limiter: RateLimiterPort,
    notifier: UserNotifierPort,
    email_token_manager: EmailTokenManagerPort,
) -> None:
    """Starts a change of email: the account takes the new address only once the link sent to it is opened.

    Whether the new address has an account or not, it gets one email, a link if free, a notice if taken: the caller
    sees the same work and the same answer, so a change reveals no account. Its own address counts as taken.

    Args:
        user: The account whose email changes, whose current password was checked.
        new_email: The address it asks for, normalized.
        limits: The limits of the email scopes.
        uow: The unit of work giving access to the user and email token repositories.
        rate_limiter: The rate limiter shared by the API processes.
        notifier: Sends the link or the notice.
        email_token_manager: Generates and hashes the link's secret.

    Raises:
        TooManyAttemptsError: If the address was sent too many emails lately, whoever asked and through which route.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the change is refused rather than unlimited.
        EmailSendError: If the email could not be sent: the user asks again, a new link replacing this one.
    """
    # Every request sends an email: without this limit, a few accounts could flood a mailbox
    scope = RateLimitScope.EMAIL_RECIPIENT
    retry_at = await rate_limiter.hit(scope, new_email, limits[scope])

    if retry_at is not None:
        # Not the email: a log never holds it
        logger.warning(
            f"Email change of user {user.id} refused by its recipient rate limit until {retry_at.isoformat()}",
            extra={"user_id": str(user.id)},
        )
        raise TooManyAttemptsError("Too many emails to this address", retry_at=retry_at)

    async with uow:
        owner = await uow.users.get_by_email(new_email)

    # Accepted risk: the free branch writes a token too, about a millisecond the delay of an email send hides
    if owner is not None:
        await notifier.send_email_change_attempt_notice(new_email)
        return

    secret = email_token_manager.generate()

    async with uow:
        await uow.email_tokens.upsert(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            email=new_email,
            token_hash=email_token_manager.hash(secret),
            expires_at=datetime.now(UTC) + email_token_manager.lifetime(EmailTokenPurpose.EMAIL_CHANGE),
            user_id=user.id,
        )

    await notifier.send_email_change_link(new_email, secret)
