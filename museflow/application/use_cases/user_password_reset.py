import logging
from datetime import UTC
from datetime import datetime

from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.types import RateLimits

logger = logging.getLogger(__name__)


async def reset_user_password(
    email: str,
    limits: RateLimits,
    uow: UnitOfWorkPort,
    rate_limiter: RateLimiterPort,
    notifier: UserNotifierPort,
    email_token_manager: EmailTokenManagerPort,
) -> None:
    """Starts a password reset: the password changes only once the link sent to the address is opened.

    Whether the address has an account or not, it gets one email, a link if it has one, a notice if not: the caller
    sees the same work and the same answer, so a reset reveals no account. An inactive account gets its link too: a
    new password does not open it, as its confirmation and the login still refuse it.

    Args:
        email: The address of the account, normalized.
        limits: The limits of the email scopes.
        uow: The unit of work giving access to the user and email token repositories.
        rate_limiter: The rate limiter shared by the API processes.
        notifier: Sends the link or the notice.
        email_token_manager: Generates and hashes the link's secret.

    Raises:
        TooManyAttemptsError: If the address was sent too many emails lately, whoever asked and through which route.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the reset is refused rather than unlimited.
        EmailSendError: If the email could not be sent: the user asks again, a new link replacing this one.
    """
    # Every request sends an email: without this limit, anyone could flood a mailbox from many addresses
    scope = RateLimitScope.EMAIL_RECIPIENT
    retry_at = await rate_limiter.hit(scope, email, limits[scope])

    if retry_at is not None:
        # Not the email: a log never holds it
        logger.warning(f"Password reset refused by its recipient rate limit until {retry_at.isoformat()}")
        raise TooManyAttemptsError("Too many emails to this address", retry_at=retry_at)

    async with uow:
        user = await uow.users.get_by_email(email)

    # Accepted risk: an address with no account may not exist, and its bounce weighs on the reputation of the sender;
    # the limits per client and per recipient keep them to a few an hour. Sending nothing would answer faster, which
    # reveals the accounts, and a simulated delay can't match a real send nor its failures.
    if user is None:
        await notifier.send_password_reset_notice(email)
        return

    secret = email_token_manager.generate()

    # Accepted risk: this branch writes a token too, about a millisecond the delay of an email send hides
    async with uow:
        await uow.email_tokens.upsert(
            purpose=EmailTokenPurpose.PASSWORD_RESET,
            email=email,
            token_hash=email_token_manager.hash(secret),
            expires_at=datetime.now(UTC) + email_token_manager.lifetime(EmailTokenPurpose.PASSWORD_RESET),
        )

    await notifier.send_password_reset_link(email, secret)
