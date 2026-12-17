import logging
from datetime import UTC
from datetime import datetime

from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.types import RateLimits

logger = logging.getLogger(__name__)


async def register_user(
    email: str,
    locale: Locale,
    allowed_emails: frozenset[str] | None,
    limits: RateLimits,
    uow: UnitOfWorkPort,
    rate_limiter: RateLimiterPort,
    notifier: UserNotifierPort,
    email_token_manager: EmailTokenManagerPort,
) -> None:
    """Starts a registration: the account is created only once the link sent to the address is opened.

    One email is sent whatever the address, a link if free, a notice if taken, a decoy to the app's own mailbox if it
    may not register: the caller sees the same work and the same answer, so a registration reveals neither the accounts
    nor who may open one. The owner of the mailbox chooses the password when opening the link: nobody can create an
    account with a password of theirs on someone else's address.

    Args:
        locale: The language of the account to create, kept with its link. A notice is written in the language of the
            owner of the address, not of whoever typed it.
        allowed_emails: The only addresses that may register, normalized as `email`; None allows them all.

    Raises:
        TooManyAttemptsError: If the address was sent too many emails lately, whoever asked and through which route.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the registration is refused rather than
            unlimited.
        EmailSendError: If the email could not be sent: the user asks again, a new link replacing this one.
    """
    # Every request sends an email: without this limit, anyone could flood a mailbox from many addresses
    scope = RateLimitScope.EMAIL_RECIPIENT
    retry_at = await rate_limiter.hit(scope, email, limits[scope])

    if retry_at is not None:
        # Not the email: a log never holds it
        logger.warning(f"Registration refused by its recipient rate limit until {retry_at.isoformat()}")
        raise TooManyAttemptsError("Too many emails to this address", retry_at=retry_at)

    async with uow:
        user = await uow.users.get_by_email(email)

    # Accepted risk: the free branch writes a token too, about a millisecond the delay of an email send hides
    if user is not None:
        await notifier.send_registration_notice(email, user.locale)
        return

    # A real send, as for a password reset: no email would answer faster. Accepted risk: checked here only, so a link
    # sent before its address left the list still works until it expires
    if allowed_emails is not None and email not in allowed_emails:
        await notifier.send_registration_decoy()
        return

    secret = email_token_manager.generate()

    async with uow:
        await uow.email_tokens.upsert(
            purpose=EmailTokenPurpose.REGISTRATION,
            email=email,
            locale=locale,
            token_hash=email_token_manager.hash(secret),
            expires_at=datetime.now(UTC) + email_token_manager.lifetime(EmailTokenPurpose.REGISTRATION),
        )

    await notifier.send_registration_link(email, secret, locale)
