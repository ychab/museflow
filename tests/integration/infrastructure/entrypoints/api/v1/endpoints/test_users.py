import asyncio
from collections.abc import Iterator
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import Any

from httpx import AsyncClient
from starlette import status

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest
from redis.asyncio import Redis

from museflow.application.ports.repositories.users import UserRepository
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.domain.entities.user import User
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.api.dependencies import get_client_ip
from museflow.infrastructure.entrypoints.api.main import app

from tests.integration.factories.models.user import UserModelFactory


@pytest.fixture
def tight_rate_limits(request: pytest.FixtureRequest) -> Iterator[None]:
    """Two hits a minute in every scope, unless the test gives other hits per setting: a limit is reached in a few
    requests."""
    hits: dict[str, int] = getattr(request, "param", {})

    with pytest.MonkeyPatch.context() as monkeypatch:
        for name in (
            "RATE_LIMIT_LOGIN_EMAIL_IP",
            "RATE_LIMIT_LOGIN_EMAIL",
            "RATE_LIMIT_LOGIN_IP",
            "RATE_LIMIT_REGISTER_IP",
        ):
            monkeypatch.setattr(app_settings, name, RateLimit(hits=hits.get(name, 2), period=timedelta(minutes=1)))
        yield


class TestUserRegister:
    async def test__nominal(
        self,
        password_hasher: PasswordHasherPort,
        access_token_manager: AccessTokenManagerPort,
        user_repository: UserRepository,
        async_client: AsyncClient,
    ) -> None:
        payload: dict[str, Any] = {
            "email": "foo@example.com",
            "password": "testtest",
        }
        url = app.url_path_for("user_register")

        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_201_CREATED

        response_data = response.json()
        assert response_data["user"]["id"] is not None
        assert response_data["user"]["email"] == payload["email"]
        assert response_data["user"]["is_active"] is True
        assert response_data["token_type"] == "Bearer"
        assert response_data["access_token"] is not None

        user = await user_repository.get_by_email(payload["email"])
        assert user is not None
        assert await password_hasher.verify(payload["password"], user.hashed_password) is True

        decoded_token = access_token_manager.decode(response_data["access_token"])
        assert decoded_token["sub"] == str(user.id)

    async def test__password_min_length(self, async_client: AsyncClient) -> None:
        payload: dict[str, Any] = {
            "email": "foo@example.com",
            "password": "test",
        }
        url = app.url_path_for("user_register")

        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        response_data = response.json()
        assert response.headers["content-type"] == "application/problem+json"
        assert "String should have at least 8 characters" in response_data["errors"][0]["msg"]

    async def test__email_lowercased(self, user_repository: UserRepository, async_client: AsyncClient) -> None:
        payload: dict[str, Any] = {
            "email": "Foo.Bar@Example.com",
            "password": "testtest",
        }
        url = app.url_path_for("user_register")

        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_201_CREATED
        assert response.json()["user"]["email"] == "foo.bar@example.com"

        user = await user_repository.get_by_email("foo.bar@example.com")
        assert user is not None

    async def test__user_already_exists__other_case(self, user: User, async_client: AsyncClient) -> None:
        payload: dict[str, Any] = {
            "email": user.email.upper(),
            "password": "testtest",
        }
        url = app.url_path_for("user_register")

        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "Email already registered"

    async def test__user_already_exists(self, user: User, async_client: AsyncClient) -> None:
        payload: dict[str, Any] = {
            "email": user.email,
            "password": "testtest",
        }
        url = app.url_path_for("user_register")

        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.headers["content-type"] == "application/problem+json"

        assert response.json() == {
            "type": "about:blank",
            "title": "Conflict",
            "status": 409,
            "detail": "Email already registered",
            "instance": url,
        }

    async def test__rate_limited(self, user: User, tight_rate_limits: None, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_register")

        response = await async_client.post(url, json={"email": "foo@example.com", "password": "testtest"})
        assert response.status_code == status.HTTP_201_CREATED
        # A refused registration counts too: a 409 tells whether an email has an account
        response = await async_client.post(url, json={"email": user.email, "password": "testtest"})
        assert response.status_code == status.HTTP_409_CONFLICT

        response = await async_client.post(url, json={"email": "bar@example.com", "password": "testtest"})
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert response.headers["content-type"] == "application/problem+json"
        retry_at = parsedate_to_datetime(response.headers["Retry-After"])
        # One interval of 30 s after the first registration, to the second of an HTTP date
        assert datetime.now(UTC) < retry_at <= datetime.now(UTC) + timedelta(seconds=31)
        assert response.json() == {
            "type": "about:blank",
            "title": "Too Many Requests",
            "status": 429,
            "detail": "Too many attempts: try again after the date in Retry-After",
            "instance": url,
        }

    async def test__rate_limiter_unavailable(self, unavailable_redis_client: Redis, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_register")

        response = await async_client.post(url, json={"email": "foo@example.com", "password": "testtest"})
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"] == "Authentication is unavailable: try again later"


class TestUserLogin:
    async def test__nominal(
        self,
        access_token_manager: AccessTokenManagerPort,
        async_client: AsyncClient,
        user: User,
    ) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {
            "username": user.email,
            "password": "testtest",
        }

        response = await async_client.post(url, headers=headers, data=payload)
        assert response.status_code == status.HTTP_200_OK

        response_data = response.json()
        assert response_data["user"]["id"] == str(user.id)
        assert response_data["user"]["email"] == str(user.email)
        assert response_data["user"]["is_active"] is True

        assert response_data["token_type"] == "Bearer"
        assert response_data["access_token"] is not None

        decoded_token = access_token_manager.decode(response_data["access_token"])
        assert decoded_token["sub"] == str(user.id)

    async def test__email_other_case(self, async_client: AsyncClient, user: User) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {
            "username": f"  {user.email.upper()} ",
            "password": "testtest",
        }

        response = await async_client.post(url, headers=headers, data=payload)
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["user"]["id"] == str(user.id)

    async def test__email_invalid(self, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {
            "username": "foo@example.com",
            "password": "testtest",
        }

        response = await async_client.post(url, headers=headers, data=payload)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.headers["www-authenticate"] == "Bearer"

        response_data = response.json()
        assert response_data["detail"] == "Invalid credentials"

    async def test__password_invalid(self, async_client: AsyncClient, user: User) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {
            "username": user.email,
            "password": "test",
        }

        response = await async_client.post(url, headers=headers, data=payload)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.headers["www-authenticate"] == "Bearer"

        response_data = response.json()
        assert response_data["detail"] == "Invalid credentials"

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__not_active(self, async_client: AsyncClient, user: User) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {
            "username": user.email,
            "password": "testtest",
        }

        response = await async_client.post(url, headers=headers, data=payload)
        assert response.status_code == status.HTTP_403_FORBIDDEN

        response_data = response.json()
        assert "User account is inactive" in response_data["detail"]

    @pytest.mark.parametrize(
        "tight_rate_limits", [{"RATE_LIMIT_LOGIN_EMAIL": 10, "RATE_LIMIT_LOGIN_IP": 10}], indirect=True
    )
    async def test__rate_limited__email_ip(
        self,
        user: User,
        tight_rate_limits: None,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "wrong"})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        # Another case of the same email: the same budget
        response = await async_client.post(
            url, headers=headers, data={"username": user.email.upper(), "password": "wrong"}
        )
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

        # Refused even with the right password: the limit answers before it is checked
        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "testtest"})
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        retry_at = parsedate_to_datetime(response.headers["Retry-After"])
        assert datetime.now(UTC) < retry_at <= datetime.now(UTC) + timedelta(seconds=31)
        assert response.json()["detail"] == "Too many attempts: try again after the date in Retry-After"

        # The owner, from another address, is not locked out
        app.dependency_overrides[get_client_ip] = lambda: "198.51.100.1"
        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "testtest"})
        assert response.status_code == status.HTTP_200_OK

    @pytest.mark.parametrize(
        "tight_rate_limits", [{"RATE_LIMIT_LOGIN_EMAIL_IP": 10, "RATE_LIMIT_LOGIN_IP": 10}], indirect=True
    )
    async def test__rate_limited__email(
        self,
        user: User,
        tight_rate_limits: None,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        app.dependency_overrides[get_client_ip] = lambda: "198.51.100.1"
        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "wrong"})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        app.dependency_overrides[get_client_ip] = lambda: "198.51.100.2"
        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "wrong"})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

        # A third address: the budget of the email, whatever the address, is spent
        app.dependency_overrides[get_client_ip] = lambda: "198.51.100.3"
        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "wrong"})
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    @pytest.mark.parametrize(
        "tight_rate_limits", [{"RATE_LIMIT_LOGIN_EMAIL_IP": 10, "RATE_LIMIT_LOGIN_EMAIL": 10}], indirect=True
    )
    async def test__rate_limited__ip(
        self,
        user: User,
        tight_rate_limits: None,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        # Unknown emails count as wrong passwords
        response = await async_client.post(
            url, headers=headers, data={"username": "foo@example.com", "password": "testtest"}
        )
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        response = await async_client.post(
            url, headers=headers, data={"username": "bar@example.com", "password": "testtest"}
        )
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

        # Another email, from the same address
        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "testtest"})
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    # One attempt allowed: the requests of a test share one database connection, which runs one query at a time
    @pytest.mark.parametrize("tight_rate_limits", [{"RATE_LIMIT_LOGIN_EMAIL_IP": 1}], indirect=True)
    async def test__rate_limited__attempts_at_once(
        self,
        user: User,
        tight_rate_limits: None,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {"username": user.email, "password": "wrong"}

        responses = await asyncio.gather(*(async_client.post(url, headers=headers, data=payload) for _ in range(10)))

        # Each attempt takes its hit before the password is checked: no more than the limit get to it
        status_codes = sorted(response.status_code for response in responses)
        assert status_codes == [status.HTTP_401_UNAUTHORIZED] + [status.HTTP_429_TOO_MANY_REQUESTS] * 9

    async def test__success__consumes_nothing(
        self,
        user: User,
        tight_rate_limits: None,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {"username": user.email, "password": "testtest"}

        for _ in range(3):
            response = await async_client.post(url, headers=headers, data=payload)
            assert response.status_code == status.HTTP_200_OK

        response = await async_client.post(url, headers=headers, data={"username": user.email, "password": "wrong"})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__rate_limiter_unavailable(
        self,
        user: User,
        unavailable_redis_client: Redis,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_login")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        payload: dict[str, Any] = {"username": user.email, "password": "testtest"}

        response = await async_client.post(url, headers=headers, data=payload)
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"] == "Authentication is unavailable: try again later"


class TestUserCurrentInfo:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__authenticated(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_200_OK

        response_data = response.json()
        assert response_data["id"] == str(user.id)
        assert response_data["email"] == str(user.email)
        assert response_data["is_active"] is True

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__not_active(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_403_FORBIDDEN

        response_data = response.json()
        assert "User account is inactive" in response_data["detail"]


class TestUserCurrentUpdate:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        payload: dict[str, Any] = {
            "email": "bar@example.com",
            "password": "blahblah",
        }
        url = app.url_path_for("user_me")

        response = await async_client.patch(url, json=payload)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("user", [{"email": "foo@example.com"}], indirect=True)
    async def test__update__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        password_hasher: PasswordHasherPort,
        async_client: AsyncClient,
    ) -> None:
        payload: dict[str, Any] = {
            "email": "bar@example.com",
            "password": "blahblah",
        }
        url = app.url_path_for("user_me")

        response = await async_client.patch(url, json=payload)
        assert response.status_code == status.HTTP_200_OK

        response_data = response.json()
        assert response_data["id"] == str(user.id)

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one()

        assert user_db.email == response_data["email"] == payload["email"]
        assert await password_hasher.verify(payload["password"], user_db.hashed_password) is True

    async def test__update_email__already_exists(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        user_other = await UserModelFactory.create_async()
        payload: dict[str, Any] = {
            "email": str(user_other.email),
        }
        url = app.url_path_for("user_me")

        response = await async_client.patch(url, json=payload)
        assert response.status_code == status.HTTP_409_CONFLICT

        response_data = response.json()
        assert response_data["detail"] == "Email already registered"

    async def test__update_email__already_exists__other_case(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        user_other = await UserModelFactory.create_async()
        payload: dict[str, Any] = {
            "email": str(user_other.email).upper(),
        }
        url = app.url_path_for("user_me")

        response = await async_client.patch(url, json=payload)
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "Email already registered"


class TestUserCurrentDelete:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me")
        response = await async_client.delete(url)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__delete(
        self,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_me")
        response = await async_client.delete(url)
        assert response.status_code == status.HTTP_204_NO_CONTENT

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one_or_none()
        assert user_db is None
