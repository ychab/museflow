import logging

from pydantic import EmailStr

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.exceptions import UserInactiveError
from museflow.domain.exceptions import UserInvalidCredentialsError
from museflow.domain.types import RateLimits

logger = logging.getLogger(__name__)


async def authenticate_user(
    email: EmailStr,
    password: str,
    client_ip: str,
    limits: RateLimits,
    uow: UnitOfWorkPort,
    password_hasher: PasswordHasherPort,
    rate_limiter: RateLimiterPort,
) -> User:
    """Authenticates a user based on their email and password.

    The failures are rate limited per email and per client address: an attempt over either limit is refused before the
    password is hashed. A success consumes nothing, so a user who logs in often never runs out.

    Args:
        email: The user's email address.
        password: The user's plain text password.
        client_ip: The address the request comes from.
        limits: The limits of the login scopes.
        uow: The unit of work giving access to the user repository.
        password_hasher: The password hasher.
        rate_limiter: The rate limiter shared by the API processes.

    Returns:
        The authenticated `User` entity.

    Raises:
        TooManyAttemptsError: If the email or the address failed too often lately.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the login is refused rather than unlimited.
        UserInvalidCredentialsError: If no user has this email, or the password does not match: the caller can't tell
            which, so the answer reveals no account.
        UserInactiveError: If the user account is not active.
    """
    # Another case of one email is another subject for the limiter: without this, each spelling gets its own budget
    subjects = {RateLimitScope.LOGIN_IP: client_ip, RateLimitScope.LOGIN_EMAIL: email.strip().lower()}

    allowed_ats = [await rate_limiter.peek(scope, subject, limits[scope]) for scope, subject in subjects.items()]
    retry_at = max((allowed_at for allowed_at in allowed_ats if allowed_at is not None), default=None)
    if retry_at is not None:
        # Neither the email nor the address: a log never holds them in clear
        logger.warning(f"Login refused by its rate limit until {retry_at.isoformat()}")
        raise TooManyAttemptsError("Too many failed logins", retry_at=retry_at)

    async with uow:
        user = await uow.users.get_by_email(email)

    # An unknown email counts as a wrong password: the limit reveals no account either
    if not user:
        password_hasher.verify_simulate(password)
        await _count_failure(subjects, limits, rate_limiter)
        raise UserInvalidCredentialsError()

    if not password_hasher.verify(password, user.hashed_password):
        await _count_failure(subjects, limits, rate_limiter)
        raise UserInvalidCredentialsError()

    if not user.is_active:
        raise UserInactiveError()

    return user


async def _count_failure(
    subjects: dict[RateLimitScope, str],
    limits: RateLimits,
    rate_limiter: RateLimiterPort,
) -> None:
    for scope, subject in subjects.items():
        await rate_limiter.hit(scope, subject, limits[scope])
