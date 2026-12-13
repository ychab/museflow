from fastapi import status
from httpx import AsyncClient

import pytest

from museflow.application.ports.security import AccessTokenManagerPort
from museflow.domain.entities.user import UserSession
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.api.main import app


class TestGetAccessTokenClaims:
    async def test__expired(
        self,
        user_session: UserSession,
        access_token_manager: AccessTokenManagerPort,
        monkeypatch: pytest.MonkeyPatch,
        async_client: AsyncClient,
    ) -> None:
        monkeypatch.setattr(app_settings, "JWT_EXPIRE_MINUTES", -1)
        token = access_token_manager.create(user_id=user_session.user_id, session_id=user_session.id)

        response = await async_client.get(
            app.url_path_for("user_me_get"), headers={"Authorization": f"Bearer {token}"}
        )

        # The code a client refreshes its token on, where any other 401 logs out
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["code"] == "access_token_expired"
        assert response.headers["WWW-Authenticate"] == "Bearer"

    async def test__invalid(self, async_client: AsyncClient) -> None:
        response = await async_client.get(
            app.url_path_for("user_me_get"), headers={"Authorization": "Bearer not-a-jwt"}
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["code"] == "access_token_invalid"
        assert response.headers["WWW-Authenticate"] == "Bearer"
