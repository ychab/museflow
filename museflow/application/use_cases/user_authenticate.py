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
from museflow.domain.utils.text import normalize_email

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

    The failures are rate limited per email and address, per email and per address. Each attempt takes its hits
    before the password is hashed, so that attempts sent at once cannot all pass: a hit is atomic, a check followed by
    a hit is not. It takes them in the three limits at once, all or none, so that an attempt refused by one holds no
    room in the others. A right password gives them back, so a user who logs in often never runs out.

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
        TooManyAttemptsError: If one of the limits is full: the password is not checked.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the login is refused rather than unlimited.
        UserInvalidCredentialsError: If no user has this email, or the password does not match: the caller can't tell
            which, so the answer reveals no account.
        UserInactiveError: If the user account is not active.
    """
    # One spelling for the lookup and the limiter: another case would get a budget of its own
    email = normalize_email(email)
    subjects = {
        RateLimitScope.LOGIN_EMAIL_IP: f"{email}|{client_ip}",
        RateLimitScope.LOGIN_EMAIL: email,
        RateLimitScope.LOGIN_IP: client_ip,
    }

    retry_at = await rate_limiter.hit_all(subjects, limits)
    if retry_at:
        # Neither the email nor the address in a log
        logger.warning(f"Login refused by its rate limit until {retry_at.isoformat()}")
        raise TooManyAttemptsError("Too many failed logins", retry_at=retry_at)

    async with uow:
        user = await uow.users.get_by_email(email)

    # An unknown email counts as a wrong password: the limit reveals no account either
    if not user:
        await password_hasher.verify_simulate(password)
        raise UserInvalidCredentialsError()

    if not await password_hasher.verify(password, user.hashed_password):
        raise UserInvalidCredentialsError()

    # The password is right: the attempt was no guess
    for scope, subject in subjects.items():
        await rate_limiter.refund(scope, subject, limits[scope])

    if not user.is_active:
        raise UserInactiveError()

    return user
