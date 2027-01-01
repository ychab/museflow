from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest import mock

import pytest

from museflow.application.use_cases.user_authenticate import authenticate_user
from museflow.domain.entities.user import User
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.exceptions import UserInactiveError
from museflow.domain.exceptions import UserInvalidCredentialsError
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.rate_limit import RateLimit


class TestAuthenticateUserUseCase:
    @pytest.fixture
    def limits(self) -> RateLimits:
        return {
            RateLimitScope.LOGIN_EMAIL_IP: RateLimit(hits=10, period=timedelta(minutes=15)),
            RateLimitScope.LOGIN_EMAIL: RateLimit(hits=100, period=timedelta(hours=1)),
            RateLimitScope.LOGIN_IP: RateLimit(hits=30, period=timedelta(minutes=15)),
        }

    async def test__authenticate__not_found(
        self,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserInvalidCredentialsError):
            await authenticate_user(
                email="foo@example.com",
                password="testtest",
                client_ip="203.0.113.7",
                limits=limits,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        mock_password_hasher.verify_simulate.assert_awaited_once_with("testtest")
        # Counted as a wrong password: the hits are kept
        mock_rate_limiter.hit_all.assert_awaited_once_with(
            {
                RateLimitScope.LOGIN_EMAIL_IP: "foo@example.com|203.0.113.7",
                RateLimitScope.LOGIN_EMAIL: "foo@example.com",
                RateLimitScope.LOGIN_IP: "203.0.113.7",
            },
            limits,
        )
        mock_rate_limiter.refund.assert_not_awaited()

    async def test__authenticate__wrong_password(
        self,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user
        mock_password_hasher.verify.return_value = False

        with pytest.raises(UserInvalidCredentialsError):
            await authenticate_user(
                email=user.email,
                password="blahblah",
                client_ip="203.0.113.7",
                limits=limits,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        mock_rate_limiter.hit_all.assert_awaited_once()
        mock_rate_limiter.refund.assert_not_awaited()

    async def test__authenticate__email_case__one_subject(
        self,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = None

        with pytest.raises(UserInvalidCredentialsError):
            await authenticate_user(
                email=" Jane.Doe@Example.com ",
                password="testtest",
                client_ip="203.0.113.7",
                limits=limits,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        mock_rate_limiter.hit_all.assert_awaited_once_with(
            {
                RateLimitScope.LOGIN_EMAIL_IP: "jane.doe@example.com|203.0.113.7",
                RateLimitScope.LOGIN_EMAIL: "jane.doe@example.com",
                RateLimitScope.LOGIN_IP: "203.0.113.7",
            },
            limits,
        )

    async def test__authenticate__rate_limited__refused_before_hashing(
        self,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        retry_at = datetime(2026, 11, 30, 12, 3, tzinfo=UTC)
        mock_rate_limiter.hit_all.return_value = retry_at

        with pytest.raises(TooManyAttemptsError) as exc_info:
            await authenticate_user(
                email="jane.doe@example.com",
                password="testtest",
                client_ip="203.0.113.7",
                limits=limits,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        assert exc_info.value.retry_at == retry_at
        # A refused attempt took nothing: there is nothing to give back
        mock_rate_limiter.refund.assert_not_awaited()
        mock_user_repository.get_by_email.assert_not_awaited()
        mock_password_hasher.verify.assert_not_awaited()
        mock_password_hasher.verify_simulate.assert_not_awaited()
        assert caplog.records[-1].levelname == "WARNING"
        assert caplog.records[-1].getMessage() == "Login refused by its rate limit until 2026-11-30T12:03:00+00:00"

    @pytest.mark.parametrize("user", [{"hashed_password": None}], indirect=True)
    async def test__authenticate__no_password__as_an_unknown_email(
        self,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user

        with pytest.raises(UserInvalidCredentialsError):
            await authenticate_user(
                email="jane.doe@example.com",
                password="testtest",
                client_ip="203.0.113.7",
                limits=limits,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        # The same work and the same hit as for a wrong password
        mock_password_hasher.verify_simulate.assert_awaited_once_with("testtest")
        mock_rate_limiter.refund.assert_not_awaited()

    async def test__authenticate__success__hits_given_back(
        self,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user
        mock_password_hasher.verify.return_value = True

        user_auth = await authenticate_user(
            email="jane.doe@example.com",
            password="testtest",
            client_ip="203.0.113.7",
            limits=limits,
            uow=mock_uow,
            password_hasher=mock_password_hasher,
            rate_limiter=mock_rate_limiter,
        )

        assert user_auth == user
        assert mock_rate_limiter.refund.await_args_list == [
            mock.call(
                RateLimitScope.LOGIN_EMAIL_IP,
                "jane.doe@example.com|203.0.113.7",
                limits[RateLimitScope.LOGIN_EMAIL_IP],
            ),
            mock.call(RateLimitScope.LOGIN_EMAIL, "jane.doe@example.com", limits[RateLimitScope.LOGIN_EMAIL]),
            mock.call(RateLimitScope.LOGIN_IP, "203.0.113.7", limits[RateLimitScope.LOGIN_IP]),
        ]

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__authenticate__inactive(
        self,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        user: User,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user

        with pytest.raises(UserInactiveError):
            await authenticate_user(
                email=user.email,
                password="testtest",
                client_ip="203.0.113.7",
                limits=limits,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                rate_limiter=mock_rate_limiter,
            )

        # The password was right: the attempt counts nowhere
        assert mock_rate_limiter.refund.await_count == 3
