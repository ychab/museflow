from fastapi import HTTPException

import pytest

from museflow.application.ports.security import AccessTokenManagerPort
from museflow.domain.entities.user import UserSession
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.api.dependencies import get_access_token_claims


class TestGetAccessTokenClaims:
    def test__expired(
        self,
        user_session: UserSession,
        access_token_manager: AccessTokenManagerPort,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "JWT_EXPIRE_MINUTES", -1)
        token = access_token_manager.create(user_id=user_session.user_id, session_id=user_session.id)

        with pytest.raises(HTTPException) as exc_info:
            get_access_token_claims(token=token, access_token_manager=access_token_manager)

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "Token has expired"
