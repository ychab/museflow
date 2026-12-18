from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest import mock

import pytest

from museflow.application.use_cases.user_email_change import change_user_email
from museflow.domain.entities.user import User
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.exceptions import UserEmailUnchangedError
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.rate_limit import RateLimit


class TestChangeUserEmailUseCase:
    @pytest.fixture
    def limits(self) -> RateLimits:
        return {RateLimitScope.EMAIL_RECIPIENT: RateLimit(hits=3, period=timedelta(hours=1))}

    @pytest.mark.parametrize(
        ("email_taken", "allowed_emails"),
        [(False, None), (True, None), (False, frozenset[str]())],
        ids=["free", "taken", "not_allowed"],
    )
    async def test__email_sent_outside_block(
        self,
        email_taken: bool,
        allowed_emails: frozenset[str] | None,
        user: User,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
        mock_user_notifier: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user if email_taken else None
        mock_email_token_manager.generate.return_value = "the-secret-of-the-link"
        sent_in_block: list[bool] = []

        async def record(*args: object) -> None:
            sent_in_block.append(mock_uow.block_open)

        mock_user_notifier.send_email_change_link.side_effect = record
        mock_user_notifier.send_email_change_attempt_notice.side_effect = record
        mock_user_notifier.send_email_change_decoy.side_effect = record

        await change_user_email(
            user=user,
            new_email="jane@example.com",
            allowed_emails=allowed_emails,
            limits=limits,
            uow=mock_uow,
            rate_limiter=mock_rate_limiter,
            notifier=mock_user_notifier,
            email_token_manager=mock_email_token_manager,
        )

        # A slow or stuck mail server never holds a transaction open
        assert sent_in_block == [False]

    async def test__rate_limited(
        self,
        user: User,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
        mock_user_notifier: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
    ) -> None:
        retry_at = datetime.now(UTC) + timedelta(minutes=10)
        mock_rate_limiter.hit.return_value = retry_at

        with pytest.raises(TooManyAttemptsError) as exc_info:
            await change_user_email(
                user=user,
                new_email="jane@example.com",
                allowed_emails=None,
                limits=limits,
                uow=mock_uow,
                rate_limiter=mock_rate_limiter,
                notifier=mock_user_notifier,
                email_token_manager=mock_email_token_manager,
            )

        assert exc_info.value.retry_at == retry_at
        mock_rate_limiter.hit.assert_awaited_once_with(
            RateLimitScope.EMAIL_RECIPIENT,
            "jane@example.com",
            limits[RateLimitScope.EMAIL_RECIPIENT],
        )
        mock_user_repository.get_by_email.assert_not_awaited()
        mock_user_notifier.send_email_change_link.assert_not_awaited()

    async def test__email__unchanged(
        self,
        user: User,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
        mock_user_notifier: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
    ) -> None:
        with pytest.raises(UserEmailUnchangedError):
            await change_user_email(
                user=user,
                new_email=user.email,
                allowed_emails=None,
                limits=limits,
                uow=mock_uow,
                rate_limiter=mock_rate_limiter,
                notifier=mock_user_notifier,
                email_token_manager=mock_email_token_manager,
            )

        # Refused before any email: none is counted, none is sent
        mock_rate_limiter.hit.assert_not_awaited()
        mock_user_notifier.send_email_change_attempt_notice.assert_not_awaited()
        mock_user_notifier.send_email_change_link.assert_not_awaited()
