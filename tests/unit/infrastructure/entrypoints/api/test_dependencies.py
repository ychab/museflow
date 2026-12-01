import logging
import uuid
from concurrent.futures import Executor
from unittest import mock

from fastapi import HTTPException

from pydantic import AnyUrl

from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest
from jwt import InvalidTokenError
from redis.asyncio import Redis

from museflow.application.outputs.security import AccessTokenClaims
from museflow.domain.entities.user import User
from museflow.infrastructure.adapters.database.unit_of_work import SQLUnitOfWork
from museflow.infrastructure.entrypoints.api.dependencies import get_access_token_claims
from museflow.infrastructure.entrypoints.api.dependencies import get_client_ip
from museflow.infrastructure.entrypoints.api.dependencies import get_current_user
from museflow.infrastructure.entrypoints.api.dependencies import get_redirect_uri
from museflow.infrastructure.entrypoints.api.dependencies import get_unit_of_work
from museflow.infrastructure.entrypoints.api.dependencies import get_wiring
from museflow.infrastructure.entrypoints.wiring import Wiring


class TestGetWiring:
    def test__opened_by_the_lifespan(self) -> None:
        request = mock.Mock()
        assert get_wiring(request) is request.app.state.wiring


class TestGetClientIp:
    @pytest.mark.parametrize(
        ("host", "expected"),
        [
            pytest.param("203.0.113.7", "203.0.113.7", id="ipv4"),
            pytest.param("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "2001:db8:1:2::/64", id="ipv6_by_its_64"),
            pytest.param("::ffff:203.0.113.7", "203.0.113.7", id="ipv4_mapped"),
            pytest.param("testclient", "testclient", id="not_an_address"),
        ],
    )
    def test__nominal(self, host: str, expected: str) -> None:
        request = mock.Mock(client=mock.Mock(host=host))
        assert get_client_ip(request) == expected

    def test__no_client(self) -> None:
        request = mock.Mock(client=None)
        assert get_client_ip(request) == "unknown"


class TestGetUnitOfWork:
    def test__new_instance_per_call(self) -> None:
        # FastAPI caches it per request only: two requests never share a unit of work.
        wiring = Wiring(mock.Mock(spec=async_sessionmaker), mock.Mock(spec=Redis), mock.Mock(spec=Executor))
        uow = get_unit_of_work(wiring)
        assert isinstance(uow, SQLUnitOfWork)
        assert get_unit_of_work(wiring) is not uow


class TestGetAccessTokenClaims:
    def test__invalid_token(self, mock_access_token_manager: mock.Mock, caplog: pytest.LogCaptureFixture) -> None:
        mock_access_token_manager.decode.side_effect = InvalidTokenError()

        with caplog.at_level(logging.DEBUG), pytest.raises(HTTPException) as exc_info:
            get_access_token_claims(token="dummy-access-token", access_token_manager=mock_access_token_manager)

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "Could not validate credentials"
        assert "Invalid token" in caplog.text


class TestGetCurrentUser:
    @pytest.fixture
    def claims(self, user: User) -> AccessTokenClaims:
        return AccessTokenClaims(user_id=user.id, session_id=uuid.uuid4())

    async def test__session_ended(
        self,
        claims: AccessTokenClaims,
        mock_uow: mock.AsyncMock,
        mock_user_session_repository: mock.AsyncMock,
    ) -> None:
        mock_user_session_repository.get_user.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(claims=claims, uow=mock_uow)

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "Session has ended"
        mock_user_session_repository.get_user.assert_awaited_once_with(claims.session_id, user_id=claims.user_id)

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__inactive(
        self,
        user: User,
        claims: AccessTokenClaims,
        mock_uow: mock.AsyncMock,
        mock_user_session_repository: mock.AsyncMock,
    ) -> None:
        mock_user_session_repository.get_user.return_value = user

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(claims=claims, uow=mock_uow)

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "User account is inactive"


class TestGetRedirectUri:
    def test__provider__unknown(self) -> None:
        with pytest.raises(ValueError, match="Unknown provider: FOO"):
            get_redirect_uri(
                provider="FOO",  # type: ignore[arg-type]
                redirect_uri=AnyUrl("https://app.example.com/spotify/callback"),
            )
