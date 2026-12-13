import pytest

from museflow.application.ports.security import AccessTokenManagerPort
from museflow.domain.entities.user import UserSession
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.api.dependencies import get_access_token_claims
from museflow.infrastructure.entrypoints.api.exceptions import AccessTokenExpiredError


class TestGetAccessTokenClaims:
    def test__expired(
        self,
        user_session: UserSession,
        access_token_manager: AccessTokenManagerPort,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "JWT_EXPIRE_MINUTES", -1)
        token = access_token_manager.create(user_id=user_session.user_id, session_id=user_session.id)

        with pytest.raises(AccessTokenExpiredError):
            get_access_token_claims(token=token, access_token_manager=access_token_manager)
