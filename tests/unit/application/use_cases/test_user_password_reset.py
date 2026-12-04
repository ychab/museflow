from datetime import timedelta
from unittest import mock

import pytest

from museflow.application.use_cases.user_password_reset import reset_user_password
from museflow.domain.entities.user import User
from museflow.domain.enums import RateLimitScope
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.rate_limit import RateLimit


class TestResetUserPasswordUseCase:
    @pytest.fixture
    def limits(self) -> RateLimits:
        return {RateLimitScope.EMAIL_RECIPIENT: RateLimit(hits=3, period=timedelta(hours=1))}

    @pytest.mark.parametrize("account", [True, False], ids=["account", "no_account"])
    async def test__email_sent_outside_block(
        self,
        account: bool,
        user: User,
        limits: RateLimits,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_rate_limiter: mock.AsyncMock,
        mock_user_notifier: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
    ) -> None:
        mock_user_repository.get_by_email.return_value = user if account else None
        mock_email_token_manager.generate.return_value = "the-secret-of-the-link"
        sent_in_block: list[bool] = []

        async def record(*args: object) -> None:
            sent_in_block.append(mock_uow.block_open)

        mock_user_notifier.send_password_reset_link.side_effect = record
        mock_user_notifier.send_password_reset_notice.side_effect = record

        await reset_user_password(
            email=user.email,
            limits=limits,
            uow=mock_uow,
            rate_limiter=mock_rate_limiter,
            notifier=mock_user_notifier,
            email_token_manager=mock_email_token_manager,
        )

        # A slow or stuck mail server never holds a transaction open
        assert sent_in_block == [False]
