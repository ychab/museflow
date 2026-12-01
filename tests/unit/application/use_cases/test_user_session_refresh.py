import logging
import uuid
from unittest import mock

import pytest

from museflow.application.use_cases.user_session_refresh import refresh_user_session
from museflow.domain.exceptions import UserSessionInvalidError


class TestRefreshUserSessionUseCase:
    async def test__malformed(
        self,
        mock_uow: mock.AsyncMock,
        mock_access_token_manager: mock.Mock,
        mock_refresh_token_manager: mock.Mock,
    ) -> None:
        with pytest.raises(UserSessionInvalidError):
            await refresh_user_session(
                refresh_token="not-a-refresh-token",
                uow=mock_uow,
                access_token_manager=mock_access_token_manager,
                refresh_token_manager=mock_refresh_token_manager,
            )

        mock_uow.__aenter__.assert_not_awaited()

    async def test__unknown_session(
        self,
        mock_uow: mock.AsyncMock,
        mock_user_session_repository: mock.AsyncMock,
        mock_access_token_manager: mock.Mock,
        mock_refresh_token_manager: mock.Mock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mock_user_session_repository.rotate.return_value = None
        mock_user_session_repository.get.return_value = None

        with caplog.at_level(logging.WARNING), pytest.raises(UserSessionInvalidError):
            await refresh_user_session(
                refresh_token=f"{uuid.uuid4()}.secret",
                uow=mock_uow,
                access_token_manager=mock_access_token_manager,
                refresh_token_manager=mock_refresh_token_manager,
            )

        # No session to end, no theft to report
        mock_user_session_repository.delete.assert_not_awaited()
        assert caplog.text == ""
