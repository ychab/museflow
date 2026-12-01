from datetime import timedelta

import pytest

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.use_cases.user_password_verify import verify_user_password
from museflow.domain.entities.user import User
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.exceptions import UserPasswordInvalidError
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.rate_limit import RateLimit


class TestVerifyUserPasswordUseCase:
    @pytest.fixture
    def limits(self) -> RateLimits:
        return {RateLimitScope.ACCOUNT_CHANGE_USER: RateLimit(hits=1, period=timedelta(minutes=15))}

    async def test__nominal__counts_nothing(
        self,
        limits: RateLimits,
        user: User,
        password_hasher: PasswordHasherPort,
        rate_limiter: RateLimiterPort,
    ) -> None:
        # A right password gives its hit back: twice under a limit of one
        for _ in range(2):
            await verify_user_password(
                user=user,
                password="testtest",
                limits=limits,
                password_hasher=password_hasher,
                rate_limiter=rate_limiter,
            )

    async def test__wrong_password__counted(
        self,
        limits: RateLimits,
        user: User,
        password_hasher: PasswordHasherPort,
        rate_limiter: RateLimiterPort,
    ) -> None:
        with pytest.raises(UserPasswordInvalidError):
            await verify_user_password(
                user=user,
                password="blahblah",
                limits=limits,
                password_hasher=password_hasher,
                rate_limiter=rate_limiter,
            )

        # Even the right password waits now
        with pytest.raises(TooManyAttemptsError):
            await verify_user_password(
                user=user,
                password="testtest",
                limits=limits,
                password_hasher=password_hasher,
                rate_limiter=rate_limiter,
            )
