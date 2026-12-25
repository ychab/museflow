import logging
from unittest import mock

import pytest

from museflow.application.inputs.user import UserUpdateInput
from museflow.application.use_cases.user_update import update_user
from museflow.domain.const import CLIENT_SETTINGS_MAX
from museflow.domain.entities.user import User
from museflow.domain.exceptions import EmailSendError
from museflow.domain.exceptions import UserClientSettingsLimitError


class TestUpdateUserUseCase:
    async def test__update_password__notice_not_sent(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_user_notifier: mock.AsyncMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_user_repository.update.return_value = user
        mock_user_notifier.send_password_change_notice.side_effect = EmailSendError()

        with caplog.at_level(logging.WARNING):
            updated_user = await update_user(
                user=user,
                user_in=UserUpdateInput(password="blahblah"),
                keep_session_id=None,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                notifier=mock_user_notifier,
            )

        # The password changed all the same: the user is not told it failed
        assert updated_user == user
        assert caplog.messages == [f"Password change notice of user {user.id} not sent"]

    @pytest.mark.parametrize(
        "user",
        [{"client_settings": {f"setting_{i}": "on" for i in range(CLIENT_SETTINGS_MAX + 1)}}],
        indirect=True,
    )
    async def test__update_client_settings__limit(
        self,
        user: User,
        mock_uow: mock.AsyncMock,
        mock_user_repository: mock.AsyncMock,
        mock_password_hasher: mock.AsyncMock,
        mock_user_notifier: mock.AsyncMock,
    ) -> None:
        mock_user_repository.update.return_value = user

        with pytest.raises(UserClientSettingsLimitError):
            await update_user(
                user=user,
                user_in=UserUpdateInput(client_settings={"theme": "dark"}),
                keep_session_id=None,
                uow=mock_uow,
                password_hasher=mock_password_hasher,
                notifier=mock_user_notifier,
            )
