import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest import mock

import pytest

from museflow.application.use_cases.user_email_change_confirm import confirm_user_email_change
from museflow.domain.entities.user import User
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.exceptions import EmailSendError
from museflow.domain.exceptions import EmailTokenInvalidError
from museflow.domain.exceptions import UserInactiveError

from tests.unit.factories.entities.user import EmailTokenFactory


class TestConfirmUserEmailChangeUseCase:
    async def test__token__unknown(
        self,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = None

        with pytest.raises(EmailTokenInvalidError):
            await confirm_user_email_change(
                token="another-secret",
                uow=mock_uow,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_user_repository.get_by_id.assert_not_awaited()
        mock_user_repository.update.assert_not_awaited()

    async def test__token__expired(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            user_id=user.id,
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        mock_user_repository.get_by_id.return_value = user

        with pytest.raises(EmailTokenInvalidError):
            await confirm_user_email_change(
                token="the-secret-of-the-link",
                uow=mock_uow,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_user_repository.update.assert_not_awaited()

    async def test__user__not_found(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            user_id=user.id,
        )
        mock_user_repository.get_by_id.return_value = None

        # The account was deleted between the link's use and its read
        with pytest.raises(EmailTokenInvalidError):
            await confirm_user_email_change(
                token="the-secret-of-the-link",
                uow=mock_uow,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_user_repository.update.assert_not_awaited()

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__user__inactive(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            user_id=user.id,
        )
        mock_user_repository.get_by_id.return_value = user

        # An inactive account changes nothing
        with pytest.raises(UserInactiveError):
            await confirm_user_email_change(
                token="the-secret-of-the-link",
                uow=mock_uow,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_user_repository.update.assert_not_awaited()
        mock_user_notifier.send_email_change_notice.assert_not_awaited()

    async def test__notice_not_sent(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            email="jane@example.com",
            user_id=user.id,
        )
        mock_user_repository.get_by_id.return_value = user
        mock_user_repository.update.return_value = user
        mock_user_notifier.send_email_change_notice.side_effect = EmailSendError()

        with caplog.at_level(logging.WARNING):
            updated_user = await confirm_user_email_change(
                token="the-secret-of-the-link",
                uow=mock_uow,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        # The email changed all the same: the user is not told it failed
        assert updated_user == user
        assert caplog.messages == [f"Email change notice of user {user.id} not sent"]
