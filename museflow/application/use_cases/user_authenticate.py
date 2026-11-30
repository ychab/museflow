import logging
from datetime import datetime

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
    a hit is not. A right password gives them back, so a user who logs in often never runs out.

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

    taken: dict[RateLimitScope, str] = {}
    retry_ats: list[datetime] = []
    for scope, subject in subjects.items():
        allowed_at = await rate_limiter.hit(scope, subject, limits[scope])
        if allowed_at is None:
            taken[scope] = subject
        else:
            retry_ats.append(allowed_at)

    if retry_ats:
        # A refused attempt counts nowhere, not even in the limits that had room for it
        await _give_back(taken, limits, rate_limiter)
        # The latest date: before it, one of the limits still refuses. Neither the email nor the address in a log.
        logger.warning(f"Login refused by its rate limit until {max(retry_ats).isoformat()}")
        raise TooManyAttemptsError("Too many failed logins", retry_at=max(retry_ats))

    async with uow:
        user = await uow.users.get_by_email(email)

    # An unknown email counts as a wrong password: the limit reveals no account either
    if not user:
        await password_hasher.verify_simulate(password)
        raise UserInvalidCredentialsError()

    if not await password_hasher.verify(password, user.hashed_password):
        raise UserInvalidCredentialsError()

    # The password is right: the attempt was no guess
    await _give_back(taken, limits, rate_limiter)

    if not user.is_active:
        raise UserInactiveError()

    return user


async def _give_back(taken: dict[RateLimitScope, str], limits: RateLimits, rate_limiter: RateLimiterPort) -> None:
    for scope, subject in taken.items():
        await rate_limiter.refund(scope, subject, limits[scope])
