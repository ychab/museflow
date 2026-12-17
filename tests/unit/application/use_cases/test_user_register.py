from datetime import timedelta
from unittest import mock

import pytest

from museflow.application.use_cases.user_register import register_user
from museflow.domain.entities.user import User
from museflow.domain.enums import Locale
from museflow.domain.enums import RateLimitScope
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.rate_limit import RateLimit


class TestRegisterUserUseCase:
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

        mock_user_notifier.send_registration_link.side_effect = record
        mock_user_notifier.send_registration_notice.side_effect = record
        mock_user_notifier.send_registration_decoy.side_effect = record

        await register_user(
            email=user.email,
            locale=Locale.EN,
            allowed_emails=allowed_emails,
            limits=limits,
            uow=mock_uow,
            rate_limiter=mock_rate_limiter,
            notifier=mock_user_notifier,
            email_token_manager=mock_email_token_manager,
        )

        # A slow or stuck mail server never holds a transaction open
        assert sent_in_block == [False]
