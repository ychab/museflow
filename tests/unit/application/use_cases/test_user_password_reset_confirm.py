import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest import mock

import pytest

from museflow.application.use_cases.user_password_reset_confirm import confirm_user_password_reset
from museflow.domain.entities.user import User
from museflow.domain.exceptions import EmailSendError
from museflow.domain.exceptions import EmailTokenInvalidError
from museflow.domain.exceptions import UserInactiveError

from tests.unit.factories.entities.user import EmailTokenFactory


class TestConfirmUserPasswordResetUseCase:
    async def test__token__unknown(
        self,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = None

        with pytest.raises(EmailTokenInvalidError):
            await confirm_user_password_reset(
                token="another-secret",
                password="blahblah",
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_user_repository.get_by_email.assert_not_awaited()
        mock_password_hasher.hash.assert_not_awaited()

    async def test__token__expired(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(
            email=user.email,
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        mock_user_repository.get_by_email.return_value = user

        with pytest.raises(EmailTokenInvalidError):
            await confirm_user_password_reset(
                token="the-secret-of-the-link",
                password="blahblah",
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_password_hasher.hash.assert_not_awaited()

    async def test__user__not_found(
        self,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(email="jane@example.com")
        mock_user_repository.get_by_email.return_value = None

        # The account was deleted, or its email changed, since the link was sent
        with pytest.raises(EmailTokenInvalidError):
            await confirm_user_password_reset(
                token="the-secret-of-the-link",
                password="blahblah",
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_password_hasher.hash.assert_not_awaited()

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__user__inactive(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(email=user.email)
        mock_user_repository.get_by_email.return_value = user
        mock_user_repository.update.return_value = user

        # The password changes, but no session opens: as for a login
        with pytest.raises(UserInactiveError):
            await confirm_user_password_reset(
                token="the-secret-of-the-link",
                password="blahblah",
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        mock_user_repository.update.assert_awaited_once()

    async def test__notice_not_sent(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_email_token_repository: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_email_token_manager: mock.Mock,
        mock_user_notifier: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_email_token_repository.consume.return_value = EmailTokenFactory.build(email=user.email)
        mock_user_repository.get_by_email.return_value = user
        mock_user_repository.update.return_value = user
        mock_user_notifier.send_password_change_notice.side_effect = EmailSendError()

        with caplog.at_level(logging.WARNING):
            updated_user = await confirm_user_password_reset(
                token="the-secret-of-the-link",
                password="blahblah",
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                email_token_manager=mock_email_token_manager,
                notifier=mock_user_notifier,
            )

        # The password changed all the same: the user is not told it failed
        assert updated_user == user
        assert caplog.messages == [f"Password change notice of user {user.id} not sent"]
