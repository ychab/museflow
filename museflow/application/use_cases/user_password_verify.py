import logging

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.domain.entities.user import User
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.exceptions import UserPasswordInvalidError
from museflow.domain.types import RateLimits

logger = logging.getLogger(__name__)


async def verify_user_password(
    user: User,
    password: str,
    limits: RateLimits,
    password_hasher: PasswordHasherPort,
    rate_limiter: RateLimiterPort,
) -> None:
    """Checks the current password of a logged-in user, before a change or the deletion of their account.

    An access token alone must not change the password or the email, nor delete the account: whoever stole one would
    take the account over, or wipe it out.
    The failures are rate limited per user, as the login's: the attempt takes its hit before the password is hashed,
    and a right password gives it back.

    Args:
        user: The logged-in user.
        password: The password they typed, in plain text.
        limits: The limits of the authentication scopes.
        password_hasher: The password hasher.
        rate_limiter: The rate limiter shared by the API processes.

    Raises:
        TooManyAttemptsError: If the user gave too many wrong passwords lately: the password is not checked.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the change is refused rather than unlimited.
        UserPasswordInvalidError: If the password is wrong.
    """
    scope = RateLimitScope.ACCOUNT_CHANGE_USER
    subject = str(user.id)

    retry_at = await rate_limiter.hit(scope, subject, limits[scope])
    if retry_at is not None:
        logger.warning(
            f"Account change of user {user.id} refused by its rate limit until {retry_at.isoformat()}",
            extra={"user_id": str(user.id)},
        )
        raise TooManyAttemptsError("Too many wrong passwords", retry_at=retry_at)

    if not await password_hasher.verify(password, user.hashed_password):
        raise UserPasswordInvalidError()

    await rate_limiter.refund(scope, subject, limits[scope])
