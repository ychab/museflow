from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest import mock

import pytest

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
        return {RateLimitScope.ACCOUNT_CHANGE_USER: RateLimit(hits=5, period=timedelta(minutes=15))}

    async def test__wrong_password(
        self,
        limits: RateLimits,
        user: User,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        mock_password_hasher.verify.return_value = False

        with pytest.raises(UserPasswordInvalidError):
            await verify_user_password(
                user=user,
                password="blahblah",
                limits=limits,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        # A failure: the hit is kept
        mock_rate_limiter.hit.assert_awaited_once_with(
            RateLimitScope.ACCOUNT_CHANGE_USER, str(user.id), limits[RateLimitScope.ACCOUNT_CHANGE_USER]
        )
        mock_rate_limiter.refund.assert_not_awaited()

    @pytest.mark.parametrize("user", [{"hashed_password": None}], indirect=True)
    async def test__no_password(
        self,
        limits: RateLimits,
        user: User,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        with pytest.raises(UserPasswordInvalidError):
            await verify_user_password(
                user=user,
                password="testtest",
                limits=limits,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        mock_rate_limiter.hit.assert_not_awaited()

    async def test__too_many_attempts(
        self,
        limits: RateLimits,
        user: User,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        allowed_at = datetime(2026, 12, 1, 12, 3, tzinfo=UTC)
        mock_rate_limiter.hit.return_value = allowed_at

        with pytest.raises(TooManyAttemptsError) as exc_info:
            await verify_user_password(
                user=user,
                password="testtest",
                limits=limits,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        assert exc_info.value.retry_at == allowed_at
        mock_password_hasher.verify.assert_not_awaited()
        mock_rate_limiter.refund.assert_not_awaited()
        assert caplog.records[-1].levelname == "WARNING"
        assert caplog.records[-1].getMessage() == (
            f"Account change of user {user.id} refused by its rate limit until 2026-12-01T12:03:00+00:00"
        )
