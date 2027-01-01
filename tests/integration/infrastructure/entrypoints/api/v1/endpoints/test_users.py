import asyncio
import json
import logging
import re
import uuid
from collections.abc import Iterator
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from typing import Final

import httpx
from httpx import AsyncClient
from starlette import status

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest
from opentelemetry.sdk.metrics.export import NumberDataPoint
from redis.asyncio import Redis

from museflow.application.outputs.security import AccessTokenClaims
from museflow.application.ports.repositories.users import UserRepository
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.domain.const import CLIENT_SETTING_KEY_MAX_LENGTH
from museflow.domain.const import CLIENT_SETTING_VALUE_MAX_LENGTH
from museflow.domain.const import CLIENT_SETTINGS_MAX
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import EmailToken
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale
from museflow.domain.enums import MusicProvider
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.infrastructure.adapters.database.models import AuthProviderTokenModel
from museflow.infrastructure.adapters.database.models import EmailTokenModel
from museflow.infrastructure.adapters.database.models import UserIdentityModel
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserPushSubscriptionModel
from museflow.infrastructure.adapters.database.models import UserSessionModel
from museflow.infrastructure.entrypoints.api.dependencies import get_client_ip
from museflow.infrastructure.entrypoints.api.main import app
from museflow.infrastructure.settings.app import app_settings
from museflow.infrastructure.settings.google import google_settings
from museflow.infrastructure.settings.smtp import smtp_settings
from museflow.infrastructure.settings.web_push import web_push_settings

from tests.conftest import MetricsCollector
from tests.integration.factories.models.user import EmailTokenModelFactory
from tests.integration.factories.models.user import UserIdentityModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.integration.factories.models.user import UserPushSubscriptionModelFactory
from tests.integration.factories.models.user import UserSessionModelFactory
from tests.integration.utils.wiremock import WireMockContext


@pytest.fixture
def push_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_push_settings, "VAPID_PRIVATE_KEY", None)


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
            "RATE_LIMIT_LOGIN_GOOGLE_IP",
            "RATE_LIMIT_EMAIL_IP",
            "RATE_LIMIT_EMAIL_RECIPIENT",
            "RATE_LIMIT_ACCOUNT_CHANGE_USER",
        ):
            monkeypatch.setattr(app_settings, name, RateLimit(hits=hits.get(name, 2), period=timedelta(minutes=1)))
        yield


class TestUserRegister:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_register")

    @pytest.fixture
    def email(self) -> str:
        """An address of the test's own: the test processes share one Mailpit, and each finds its emails by it."""
        return f"{uuid.uuid4()}@example.com"

    async def test__nominal__email_free(
        self,
        url: str,
        email: str,
        async_session_db: AsyncSession,
        email_token_manager: EmailTokenManagerPort,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        collect_metrics: MetricsCollector,
    ) -> None:
        response = await async_client.post(url, json={"email": email.upper(), "locale": "fr"})

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{email}"'})
        messages = search_response.json()["messages"]
        assert len(messages) == 1
        assert messages[0]["Subject"] == "Confirmez votre email pour créer votre compte MuseFlow"
        message_response = await mailpit_client.get(f"/api/v1/message/{messages[0]['ID']}")
        link = re.search(r"https://app\.example\.com/register/confirm#token=([\w-]+)", message_response.json()["Text"])
        assert link is not None

        # The link only: the account waits for it to be opened
        email_token_db = await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.email == email))
        assert email_token_db is not None
        assert email_token_db.purpose == EmailTokenPurpose.REGISTRATION
        assert email_token_db.locale == Locale.FR
        assert email_token_db.token_hash == email_token_manager.hash(link.group(1))
        assert await async_session_db.scalar(select(UserModel).where(UserModel.email == email)) is None

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "registration_link",
            "museflow.email.outcome": "sent",
        }

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com", "locale": Locale.FR}], indirect=True)
    async def test__nominal__email_taken(
        self,
        url: str,
        user: User,
        async_session_db: AsyncSession,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        collect_metrics: MetricsCollector,
    ) -> None:
        response = await async_client.post(url, json={"email": user.email, "locale": "en"})

        # The same answer as for a free address: a registration reveals no account
        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        # In the owner's language, not in the one of whoever typed the address
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == [
            "Quelqu'un a tenté de s'inscrire avec votre email sur MuseFlow"
        ]
        assert (
            await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.email == user.email)) is None
        )

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "registration_notice",
            "museflow.email.outcome": "sent",
        }

    async def test__allowed_emails__on_the_list(
        self,
        url: str,
        email: str,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({email}))

        response = await async_client.post(url, json={"email": email.upper(), "locale": "en"})

        assert response.status_code == status.HTTP_202_ACCEPTED
        email_token_db = await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.email == email))
        assert email_token_db is not None

    async def test__allowed_emails__off_the_list(
        self,
        url: str,
        email: str,
        async_session_db: AsyncSession,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        collect_metrics: MetricsCollector,
    ) -> None:
        # A decoy mailbox of the test's own: the test processes share one Mailpit
        decoy_recipient = f"{uuid.uuid4()}@example.com"
        monkeypatch.setattr(smtp_settings, "DECOY_RECIPIENT", decoy_recipient)
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({"allowed@example.com"}))

        response = await async_client.post(url, json={"email": email, "locale": "en"})

        # The same answer as for an allowed address: a registration does not reveal the list
        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        # The same work too, an email sent, but to the decoy mailbox; no link, so no account to confirm
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{decoy_recipient}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == [
            "MuseFlow: a registration for an address that may not register"
        ]
        message_response = await mailpit_client.get(f"/api/v1/message/{messages[0]['ID']}")
        assert email not in message_response.json()["Text"]
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{email}"'})
        assert search_response.json()["messages_count"] == 0
        assert await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.email == email)) is None

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "registration_decoy",
            "museflow.email.outcome": "sent",
        }

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com", "locale": Locale.EN}], indirect=True)
    async def test__allowed_emails__off_the_list__email_taken(
        self,
        url: str,
        user: User,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({"allowed@example.com"}))

        response = await async_client.post(url, json={"email": user.email, "locale": "en"})

        # The owner of an account still learns that someone typed their address
        assert response.status_code == status.HTTP_202_ACCEPTED
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == [
            "Someone tried to register with your email on MuseFlow"
        ]

    async def test__link_replaced(
        self,
        url: str,
        email: str,
        async_session_db: AsyncSession,
        email_token_manager: EmailTokenManagerPort,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        await async_client.post(url, json={"email": email, "locale": "en"})
        await async_client.post(url, json={"email": email, "locale": "en"})

        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{email}"'})
        # Newest first
        latest_id = search_response.json()["messages"][0]["ID"]
        message_response = await mailpit_client.get(f"/api/v1/message/{latest_id}")
        link = re.search(r"#token=([\w-]+)", message_response.json()["Text"])
        assert link is not None

        email_tokens_db = await async_session_db.scalars(select(EmailTokenModel).where(EmailTokenModel.email == email))
        assert [email_token_db.token_hash for email_token_db in email_tokens_db] == [
            email_token_manager.hash(link.group(1))
        ]

    async def test__email_invalid(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.post(url, json={"email": "not-an-email", "locale": "en"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.headers["content-type"] == "application/problem+json"

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__rate_limited__ip(
        self,
        url: str,
        email: str,
        user: User,
        tight_rate_limits: None,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"email": email, "locale": "en"})
        assert response.status_code == status.HTTP_202_ACCEPTED
        response = await async_client.post(url, json={"email": user.email, "locale": "en"})
        assert response.status_code == status.HTTP_202_ACCEPTED

        response = await async_client.post(url, json={"email": f"{uuid.uuid4()}@example.com", "locale": "en"})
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
            "code": "too_many_attempts",
        }

    @pytest.mark.parametrize("tight_rate_limits", [{"RATE_LIMIT_EMAIL_IP": 10}], indirect=True)
    async def test__rate_limited__email(
        self,
        url: str,
        email: str,
        tight_rate_limits: None,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        await async_client.post(url, json={"email": email, "locale": "en"})
        await async_client.post(url, json={"email": email, "locale": "en"})

        response = await async_client.post(url, json={"email": email, "locale": "en"})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{email}"'})
        assert search_response.json()["messages_count"] == 2

    async def test__rate_limiter_unavailable(
        self,
        url: str,
        email: str,
        unavailable_redis_client: Redis,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"email": email, "locale": "en"})

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"] == "Authentication is unavailable: try again later"

    async def test__email_not_sent(
        self,
        url: str,
        email: str,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        collect_metrics: MetricsCollector,
    ) -> None:
        # Nothing listens on port 1: the connection is refused at once
        monkeypatch.setattr(smtp_settings, "PORT", 1)

        response = await async_client.post(url, json={"email": email, "locale": "en"})

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"] == "The email could not be sent: try again later"

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "registration_link",
            "museflow.email.outcome": "failed",
        }


class TestUserRegisterConfirm:
    TOKEN: Final[str] = "the-secret-of-the-link"

    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_register_confirm")

    @pytest.fixture
    async def email_token(
        self,
        request: pytest.FixtureRequest,
        email_token_manager: EmailTokenManagerPort,
    ) -> EmailToken:
        params = getattr(request, "param", {})
        params.setdefault("purpose", EmailTokenPurpose.REGISTRATION)
        params.setdefault("token_hash", email_token_manager.hash(self.TOKEN))

        email_token_db = await EmailTokenModelFactory.create_async(**params)
        return email_token_db.to_entity()

    @pytest.mark.parametrize("email_token", [{"locale": Locale.FR}], indirect=True)
    async def test__nominal(
        self,
        url: str,
        email_token: EmailToken,
        async_session_db: AsyncSession,
        password_hasher: PasswordHasherPort,
        access_token_manager: AccessTokenManagerPort,
        user_repository: UserRepository,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"token": self.TOKEN, "password": "testtest"})

        assert response.status_code == status.HTTP_201_CREATED
        assert response.headers["Cache-Control"] == "no-store"
        response_data = response.json()
        assert response_data["user"]["email"] == email_token.email
        assert response_data["user"]["locale"] == Locale.FR
        assert response_data["user"]["is_active"] is True
        assert response_data["token_type"] == "Bearer"
        assert response_data["expires_in"] == app_settings.JWT_EXPIRE_MINUTES * 60

        user = await user_repository.get_by_email(email_token.email)
        assert user is not None
        assert user.hashed_password is not None
        assert await password_hasher.verify("testtest", user.hashed_password) is True
        # Registered and logged in: the tokens name a session of the new user
        claims = access_token_manager.decode(response_data["access_token"])
        assert claims.user_id == user.id
        assert response_data["refresh_token"].startswith(f"{claims.session_id}.")
        # The link opens once
        assert (
            await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.id == email_token.id)) is None
        )

    @pytest.mark.parametrize(
        ("email_token", "token"),
        [
            ({}, "another-secret"),
            ({"expires_at": datetime.now(UTC) - timedelta(minutes=1)}, TOKEN),
        ],
        ids=["unknown", "expired"],
        indirect=["email_token"],
    )
    async def test__token__invalid(
        self,
        url: str,
        email_token: EmailToken,
        token: str,
        user_repository: UserRepository,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"token": token, "password": "testtest"})

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["detail"] == "Invalid or expired link"
        assert await user_repository.get_by_email(email_token.email) is None

    async def test__token__used_twice(self, url: str, email_token: EmailToken, async_client: AsyncClient) -> None:
        await async_client.post(url, json={"token": self.TOKEN, "password": "testtest"})

        response = await async_client.post(url, json={"token": self.TOKEN, "password": "othertest"})

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["detail"] == "Invalid or expired link"

    @pytest.mark.parametrize(
        ("user", "email_token"),
        [({"email": "jane@example.com"}, {"email": "jane@example.com"})],
        indirect=True,
    )
    async def test__user_already_exists(
        self,
        url: str,
        user: User,
        email_token: EmailToken,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"token": self.TOKEN, "password": "testtest"})

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "Email already registered"

    async def test__password_min_length(self, url: str, email_token: EmailToken, async_client: AsyncClient) -> None:
        response = await async_client.post(url, json={"token": self.TOKEN, "password": "test"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "String should have at least 8 characters" in response.json()["errors"][0]["msg"]


class TestUserPasswordReset:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_password_reset")

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__nominal__account(
        self,
        url: str,
        user: User,
        async_session_db: AsyncSession,
        email_token_manager: EmailTokenManagerPort,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        collect_metrics: MetricsCollector,
    ) -> None:
        response = await async_client.post(url, json={"email": user.email.upper()})

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        messages = search_response.json()["messages"]
        assert len(messages) == 1
        assert messages[0]["Subject"] == "Reset your MuseFlow password"
        message_response = await mailpit_client.get(f"/api/v1/message/{messages[0]['ID']}")
        link = re.search(
            r"https://app\.example\.com/password/reset/confirm#token=([\w-]+)",
            message_response.json()["Text"],
        )
        assert link is not None

        email_token_db = await async_session_db.scalar(
            select(EmailTokenModel).where(EmailTokenModel.email == user.email)
        )
        assert email_token_db is not None
        assert email_token_db.purpose == EmailTokenPurpose.PASSWORD_RESET
        assert email_token_db.token_hash == email_token_manager.hash(link.group(1))
        # Shorter than a registration link: it hands the account over
        expires_at = datetime.now(UTC) + timedelta(minutes=app_settings.PASSWORD_RESET_LINK_EXPIRE_MINUTES)
        assert expires_at - timedelta(minutes=1) < email_token_db.expires_at <= expires_at

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "password_reset_link",
            "museflow.email.outcome": "sent",
        }

    async def test__nominal__no_account(
        self,
        url: str,
        async_session_db: AsyncSession,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        collect_metrics: MetricsCollector,
    ) -> None:
        email = f"{uuid.uuid4()}@example.com"
        # A decoy mailbox of the test's own: the test processes share one Mailpit
        decoy_recipient = f"{uuid.uuid4()}@example.com"
        monkeypatch.setattr(smtp_settings, "DECOY_RECIPIENT", decoy_recipient)

        response = await async_client.post(url, json={"email": email})

        # The same answer as for an account: a reset reveals none
        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        # The same work too, an email sent, but to the decoy mailbox: the address typed may bounce
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{decoy_recipient}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == [
            "MuseFlow: a password reset for an address with no account"
        ]
        message_response = await mailpit_client.get(f"/api/v1/message/{messages[0]['ID']}")
        assert email not in message_response.json()["Text"]
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{email}"'})
        assert search_response.json()["messages_count"] == 0
        assert await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.email == email)) is None

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "password_reset_decoy",
            "museflow.email.outcome": "sent",
        }

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    @pytest.mark.parametrize("tight_rate_limits", [{"RATE_LIMIT_EMAIL_IP": 10}], indirect=True)
    async def test__rate_limited__recipient_shared_with_register(
        self,
        url: str,
        user: User,
        tight_rate_limits: None,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        await async_client.post(app.url_path_for("user_register"), json={"email": user.email, "locale": "en"})
        await async_client.post(url, json={"email": user.email})

        # A mailbox gets a few emails an hour, whichever route sends them
        response = await async_client.post(url, json={"email": user.email})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        assert search_response.json()["messages_count"] == 2

    async def test__rate_limited__ip_shared_with_register(
        self,
        url: str,
        tight_rate_limits: None,
        async_client: AsyncClient,
    ) -> None:
        await async_client.post(
            app.url_path_for("user_register"), json={"email": f"{uuid.uuid4()}@example.com", "locale": "en"}
        )
        await async_client.post(url, json={"email": f"{uuid.uuid4()}@example.com"})

        response = await async_client.post(url, json={"email": f"{uuid.uuid4()}@example.com"})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Retry-After" in response.headers

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    @pytest.mark.parametrize("account", [True, False], ids=["account", "no_account"])
    async def test__email_not_sent(
        self,
        url: str,
        user: User,
        account: bool,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        email = user.email if account else f"{uuid.uuid4()}@example.com"
        # Nothing listens on port 1: the connection is refused at once
        monkeypatch.setattr(smtp_settings, "PORT", 1)

        response = await async_client.post(url, json={"email": email})

        # The same failure with or without an account
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"] == "The email could not be sent: try again later"


class TestUserPasswordResetConfirm:
    TOKEN: Final[str] = "the-secret-of-the-link"

    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_password_reset_confirm")

    @pytest.fixture
    async def email_token(
        self,
        request: pytest.FixtureRequest,
        user: User,
        email_token_manager: EmailTokenManagerPort,
    ) -> EmailToken:
        params = getattr(request, "param", {})
        params.setdefault("purpose", EmailTokenPurpose.PASSWORD_RESET)
        params.setdefault("email", user.email)
        params.setdefault("token_hash", email_token_manager.hash(self.TOKEN))

        email_token_db = await EmailTokenModelFactory.create_async(**params)
        return email_token_db.to_entity()

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__nominal(
        self,
        url: str,
        user: User,
        user_session: UserSession,
        email_token: EmailToken,
        async_session_db: AsyncSession,
        password_hasher: PasswordHasherPort,
        access_token_manager: AccessTokenManagerPort,
        user_repository: UserRepository,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        collect_metrics: MetricsCollector,
    ) -> None:
        email_change_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            user_id=user.id,
        )

        response = await async_client.post(url, json={"token": self.TOKEN, "new_password": "blahblah"})

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["Cache-Control"] == "no-store"
        response_data = response.json()
        assert response_data["user"]["id"] == str(user.id)

        user_updated = await user_repository.get_by_email(user.email)
        assert user_updated is not None
        assert user_updated.hashed_password is not None
        assert await password_hasher.verify("blahblah", user_updated.hashed_password) is True
        # Whoever knew the former password is logged out; the owner is logged in again
        claims = access_token_manager.decode(response_data["access_token"])
        session_ids = await async_session_db.scalars(
            select(UserSessionModel.id).where(UserSessionModel.user_id == user.id)
        )
        assert set(session_ids) == {claims.session_id}
        assert claims.session_id != user_session.id
        # The link opens once, and an email change whoever knew the former password asked no longer opens
        email_token_ids = await async_session_db.scalars(
            select(EmailTokenModel.id).where(EmailTokenModel.id.in_([email_token.id, email_change_token_db.id]))
        )
        assert list(email_token_ids) == []
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == ["Your MuseFlow password changed"]

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "password_change_notice",
            "museflow.email.outcome": "sent",
        }

    @pytest.mark.parametrize("email_token", [{"purpose": EmailTokenPurpose.REGISTRATION}], indirect=True)
    async def test__token__other_purpose(
        self,
        url: str,
        user: User,
        email_token: EmailToken,
        user_repository: UserRepository,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"token": self.TOKEN, "new_password": "blahblah"})

        # A registration link sets no password
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["detail"] == "Invalid or expired link"
        user_db = await user_repository.get_by_email(user.email)
        assert user_db is not None
        assert user_db.hashed_password == user.hashed_password

    async def test__token__used_twice(self, url: str, email_token: EmailToken, async_client: AsyncClient) -> None:
        await async_client.post(url, json={"token": self.TOKEN, "new_password": "blahblah"})

        response = await async_client.post(url, json={"token": self.TOKEN, "new_password": "othertest"})

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["detail"] == "Invalid or expired link"

    async def test__password_min_length(self, url: str, email_token: EmailToken, async_client: AsyncClient) -> None:
        response = await async_client.post(url, json={"token": self.TOKEN, "new_password": "test"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "String should have at least 8 characters" in response.json()["errors"][0]["msg"]


class TestUserLogin:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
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
        assert response_data["expires_in"] == app_settings.JWT_EXPIRE_MINUTES * 60
        assert response.headers["Cache-Control"] == "no-store"

        claims = access_token_manager.decode(response_data["access_token"])
        assert claims.user_id == user.id

        # Only the hash of the refresh token is stored
        session_id, _, secret = response_data["refresh_token"].partition(".")
        assert session_id == str(claims.session_id)
        user_session_db = await async_session_db.get(UserSessionModel, claims.session_id)
        assert user_session_db is not None
        assert user_session_db.user_id == user.id
        assert user_session_db.refresh_token_hash == refresh_token_manager.hash(secret)
        assert user_session_db.expires_at > datetime.now(UTC) + timedelta(days=app_settings.SESSION_EXPIRE_DAYS - 1)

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

    async def test__username__unstorable(self, async_client: AsyncClient) -> None:
        response = await async_client.post(
            app.url_path_for("user_login"), data={"username": "foo\x00@example.com", "password": "testtest"}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["errors"][0]["loc"] == ["body", "username"]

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


@pytest.mark.wiremock("spotify")
class TestUserLoginGoogle:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_login_google")

    @pytest.fixture
    def payload(self) -> dict[str, str]:
        return {
            "code": "4/dummy-code",
            "code_verifier": "dummy-verifier-of-the-browser-43-characters-long",
            "nonce": "dummy-nonce-of-the-browser",
            "redirect_uri": "https://app.example.com/login/google",
            "locale": "fr",
        }

    async def test__email_free__account_created(
        self,
        url: str,
        payload: dict[str, str],
        google_claims: dict[str, Any],
        google_token_stub: None,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["user"]["email"] == google_claims["email"]
        assert response.json()["user"]["locale"] == "fr"
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.email == google_claims["email"]))
        assert user_db is not None
        assert user_db.hashed_password is None

        # The session is a login's, and tells the client that the account has no password
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
        response = await async_client.get(app.url_path_for("user_me_get"), headers=headers)
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["has_password"] is False

        # A second login finds the account
        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["user"]["id"] == str(user_db.id)

    async def test__no_password__set_through_the_reset_link(
        self,
        url: str,
        payload: dict[str, str],
        google_claims: dict[str, Any],
        google_token_stub: None,
        email_token_manager: EmailTokenManagerPort,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json=payload)
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
        login_url = app.url_path_for("user_login")
        credentials = {"username": google_claims["email"], "password": "my-new-password"}

        # Without a password: no login by email, and no deletion
        response = await async_client.post(login_url, data=credentials)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        response = await async_client.request(
            "DELETE", app.url_path_for("user_delete"), headers=headers, json={"current_password": "anything"}
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["code"] == "password_wrong"

        await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.PASSWORD_RESET,
            email=google_claims["email"],
            token_hash=email_token_manager.hash("dummy-secret"),
        )
        response = await async_client.post(
            app.url_path_for("user_password_reset_confirm"),
            json={"token": "dummy-secret", "new_password": "my-new-password"},
        )
        assert response.status_code == status.HTTP_200_OK

        # Both ways in
        response = await async_client.post(login_url, data=credentials)
        assert response.status_code == status.HTTP_200_OK
        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_200_OK

    @pytest.mark.parametrize("google_claims", [{"email": "Jane.Linked@gmail.com"}], indirect=True)
    @pytest.mark.parametrize("user", [{"email": "jane.linked@gmail.com", "locale": Locale.EN}], indirect=True)
    async def test__email_taken__linked(
        self,
        url: str,
        payload: dict[str, str],
        user: User,
        google_token_stub: None,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # The list is for new accounts only
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({"allowed@example.com"}))

        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["user"]["id"] == str(user.id)
        # The account keeps its own language, and its password
        assert response.json()["user"]["locale"] == "en"
        response = await async_client.post(
            app.url_path_for("user_login"), data={"username": user.email, "password": "testtest"}
        )
        assert response.status_code == status.HTTP_200_OK

    @pytest.mark.parametrize("google_claims", [{"sub": "known-subject", "email": "moved@corp.example"}], indirect=True)
    async def test__identity_known__whatever_its_email(
        self,
        url: str,
        payload: dict[str, str],
        user: User,
        google_token_stub: None,
        async_client: AsyncClient,
    ) -> None:
        await UserIdentityModelFactory.create_async(user_id=user.id, subject="known-subject")

        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["user"]["id"] == str(user.id)

    @pytest.mark.parametrize("google_claims", [{"email": "jane@corp.example"}], indirect=True)
    @pytest.mark.parametrize("user", [{"email": "jane@corp.example"}], indirect=True)
    async def test__email_untrusted(
        self,
        url: str,
        payload: dict[str, str],
        user: User,
        google_token_stub: None,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["code"] == "identity_email_untrusted"
        stmt = select(UserIdentityModel).where(UserIdentityModel.user_id == user.id)
        assert await async_session_db.scalar(stmt) is None

    async def test__allowed_emails__off_the_list(
        self,
        url: str,
        payload: dict[str, str],
        google_token_stub: None,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({"allowed@example.com"}))

        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["code"] == "registration_not_allowed"

    @pytest.mark.parametrize("google_claims", [{"email": "jane.inactive@gmail.com"}], indirect=True)
    @pytest.mark.parametrize("user", [{"email": "jane.inactive@gmail.com", "is_active": False}], indirect=True)
    async def test__not_active__not_linked(
        self,
        url: str,
        payload: dict[str, str],
        user: User,
        google_token_stub: None,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["code"] == "account_inactive"
        stmt = select(UserIdentityModel).where(UserIdentityModel.user_id == user.id)
        assert await async_session_db.scalar(stmt) is None

    @pytest.mark.parametrize("google_claims", [{"nonce": "nonce-of-another-login"}], indirect=True)
    async def test__code_invalid(
        self,
        url: str,
        payload: dict[str, str],
        google_token_stub: None,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["code"] == "identity_code_invalid"

    async def test__google_unavailable(
        self,
        url: str,
        payload: dict[str, str],
        google_token_path: str,
        spotify_wiremock: WireMockContext,
        async_client: AsyncClient,
    ) -> None:
        spotify_wiremock.create_mapping(method="POST", url_path=google_token_path, status=503)

        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["code"] == "identity_provider_unavailable"

    async def test__rate_limited__successes_too(
        self,
        url: str,
        payload: dict[str, str],
        tight_rate_limits: None,
        google_token_path: str,
        google_token_stub: None,
        spotify_wiremock: WireMockContext,
        async_client: AsyncClient,
    ) -> None:
        for _ in range(2):
            response = await async_client.post(url, json=payload)
            assert response.status_code == status.HTTP_200_OK

        response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Retry-After" in response.headers
        assert len(spotify_wiremock.get_requests(google_token_path)) == 2


class TestUserLoginGoogleNotConfigured:
    async def test__refused(self, async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(google_settings, "CLIENT_ID", None)

        response = await async_client.post(
            app.url_path_for("user_login_google"),
            json={
                "code": "4/dummy-code",
                "code_verifier": "dummy-verifier-of-the-browser-43-characters-long",
                "nonce": "dummy-nonce-of-the-browser",
                "redirect_uri": "https://app.example.com/login/google",
                "locale": "fr",
            },
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["code"] == "google_login_not_configured"


class TestUserTokenRefresh:
    @pytest.fixture
    def secret(self, refresh_token_manager: RefreshTokenManagerPort) -> str:
        return refresh_token_manager.generate()

    @pytest.fixture
    async def user_session(
        self, user: User, secret: str, refresh_token_manager: RefreshTokenManagerPort
    ) -> UserSession:
        """A session whose current refresh token holds `secret`."""
        user_session_db = await UserSessionModelFactory.create_async(
            user_id=user.id,
            refresh_token_hash=refresh_token_manager.hash(secret),
        )
        return user_session_db.to_entity()

    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        secret: str,
        access_token_manager: AccessTokenManagerPort,
        refresh_token_manager: RefreshTokenManagerPort,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_token_refresh")

        response = await async_client.post(url, json={"refresh_token": f"{user_session.id}.{secret}"})
        assert response.status_code == status.HTTP_200_OK

        response_data = response.json()
        assert response_data["token_type"] == "Bearer"
        assert response_data["expires_in"] == app_settings.JWT_EXPIRE_MINUTES * 60
        assert response.headers["Cache-Control"] == "no-store"
        assert access_token_manager.decode(response_data["access_token"]) == AccessTokenClaims(
            user_id=user_session.user_id,
            session_id=user_session.id,
        )

        # The same session, now holding the new token only
        session_id, _, new_secret = response_data["refresh_token"].partition(".")
        assert session_id == str(user_session.id)
        assert new_secret != secret
        user_session_db = await async_session_db.get(UserSessionModel, user_session.id)
        assert user_session_db is not None
        assert user_session_db.refresh_token_hash == refresh_token_manager.hash(new_secret)

    async def test__reused(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        secret: str,
        async_client: AsyncClient,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        url = app.url_path_for("user_token_refresh")
        payload = {"refresh_token": f"{user_session.id}.{secret}"}
        response = await async_client.post(url, json=payload)
        assert response.status_code == status.HTTP_200_OK
        access_token = response.json()["access_token"]

        with caplog.at_level(logging.WARNING):
            response = await async_client.post(url, json=payload)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["detail"] == "Invalid refresh token: log in again"
        assert response.json()["code"] == "refresh_token_invalid"
        assert f"Refresh token of session {user_session.id}" in caplog.text
        assert (
            await async_session_db.scalar(select(UserSessionModel).where(UserSessionModel.id == user_session.id))
            is None
        )

        # The tokens the first refresh gave are ended too: the API can't tell the thief from the user
        response = await async_client.get(
            app.url_path_for("user_me_get"),
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["detail"] == "Session has ended"
        assert response.json()["code"] == "user_session_ended"

    async def test__malformed(self, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_token_refresh")

        response = await async_client.post(url, json={"refresh_token": "not-a-refresh-token"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["detail"] == "Invalid refresh token: log in again"


class TestUserLogout:
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(app.url_path_for("user_logout"))
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert (
            await async_session_db.scalar(select(UserSessionModel).where(UserSessionModel.id == user_session.id))
            is None
        )

        # Before its exp: the session is checked at each request
        response = await async_client.get(app.url_path_for("user_me_get"))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["detail"] == "Session has ended"
        assert response.json()["code"] == "user_session_ended"

    async def test__other_sessions_kept(
        self,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        other_session_db = await UserSessionModelFactory.create_async(user_id=user.id)

        response = await async_client.post(app.url_path_for("user_logout"))
        assert response.status_code == status.HTTP_204_NO_CONTENT

        assert await async_session_db.get(UserSessionModel, other_session_db.id) is not None

    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.post(app.url_path_for("user_logout"))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED


class TestUserCurrentInfo:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me_get")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__authenticated(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me_get")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_200_OK

        response_data = response.json()
        assert response_data["id"] == str(user.id)
        assert response_data["email"] == str(user.email)
        assert response_data["locale"] == user.locale
        assert response_data["is_active"] is True
        assert response_data["has_password"] is True
        assert response_data["providers"] == []

    async def test__provider_connected(
        self,
        async_session_db: AsyncSession,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_me_get")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_200_OK

        stmt = select(AuthProviderTokenModel.connected_at).where(AuthProviderTokenModel.id == auth_token.id)
        connected_at = (await async_session_db.execute(stmt)).scalar_one()
        providers = response.json()["providers"]
        assert [
            {"provider": provider["provider"], "connected_at": datetime.fromisoformat(provider["connected_at"])}
            for provider in providers
        ] == [{"provider": MusicProvider.SPOTIFY, "connected_at": connected_at}]

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__not_active(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me_get")
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_403_FORBIDDEN

        response_data = response.json()
        assert "User account is inactive" in response_data["detail"]


class TestUserCurrentUpdate:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_me_update")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.patch(url, json={"locale": "fr"})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("user", [{"locale": Locale.EN}], indirect=True)
    async def test__nominal(
        self,
        url: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.patch(url, json={"locale": "fr"})

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        assert response_data["id"] == str(user.id)
        assert response_data["locale"] == Locale.FR
        assert response_data["providers"] == []
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.id == user.id))
        assert user_db is not None
        assert user_db.locale == Locale.FR

    @pytest.mark.parametrize(
        "user",
        [{"locale": Locale.FR, "client_settings": {"theme": "dark", "rating_mode": "swipe", "density": "compact"}}],
        indirect=True,
    )
    async def test__client_settings__merged(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.patch(
            url,
            json={"client_settings": {"theme": "light", "rating_mode": None, "unknown": None, "font": "large"}},
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["client_settings"] == {"theme": "light", "density": "compact", "font": "large"}
        assert response.json()["locale"] == Locale.FR

        # As another device reads them
        response = await async_client.get(app.url_path_for("user_me_get"))
        assert response.json()["client_settings"] == {"theme": "light", "density": "compact", "font": "large"}

    @pytest.mark.parametrize(
        "user",
        [{"locale": Locale.EN, "client_settings": {f"setting_{i}": "on" for i in range(CLIENT_SETTINGS_MAX)}}],
        indirect=True,
    )
    async def test__client_settings__limit(
        self,
        url: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.patch(url, json={"locale": "es", "client_settings": {"theme": "dark"}})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["code"] == "client_settings_limit"
        # Nothing is updated, the locale sent along included
        stmt = select(UserModel.client_settings, UserModel.locale).where(UserModel.id == user.id)
        row = (await async_session_db.execute(stmt)).one()
        assert row.client_settings == user.client_settings
        assert row.locale == Locale.EN

        # One removed makes room for another
        response = await async_client.patch(url, json={"client_settings": {"setting_0": None, "theme": "dark"}})
        assert response.status_code == status.HTTP_200_OK
        client_settings = response.json()["client_settings"]
        assert len(client_settings) == CLIENT_SETTINGS_MAX
        assert "setting_0" not in client_settings
        assert client_settings["theme"] == "dark"

    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param({}, id="empty"),
            pytest.param({"locale": None}, id="locale_null"),
            pytest.param({"client_settings": None}, id="client_settings_null"),
            pytest.param({"client_settings": {"": "dark"}}, id="key_empty"),
            pytest.param({"client_settings": {"k" * (CLIENT_SETTING_KEY_MAX_LENGTH + 1): "dark"}}, id="key_too_long"),
            pytest.param({"client_settings": {"the\x00me": "dark"}}, id="key_nul"),
            pytest.param({"client_settings": {"the\ud800me": "dark"}}, id="key_surrogate"),
            pytest.param(
                {"client_settings": {"theme": "v" * (CLIENT_SETTING_VALUE_MAX_LENGTH + 1)}}, id="value_too_long"
            ),
            pytest.param({"client_settings": {"theme": "da\x00rk"}}, id="value_nul"),
            pytest.param({"client_settings": {"theme": "da\ud800rk"}}, id="value_surrogate"),
            pytest.param({"client_settings": {"theme": {"name": "dark"}}}, id="value_nested"),
            pytest.param(
                {"client_settings": {f"setting_{i}": "on" for i in range(CLIENT_SETTINGS_MAX + 1)}}, id="too_many"
            ),
        ],
    )
    async def test__invalid(
        self,
        url: str,
        payload: dict[str, Any],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.patch(
            url,
            # Escaped, as a client may send it: httpx can't encode a lone surrogate
            content=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["code"] == "validation_error"

    async def test__client_settings__too_many__one_error(
        self,
        url: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        # Each value is invalid too: an error for each would answer far more than what was sent
        response = await async_client.patch(
            url, json={"client_settings": {f"setting_{i}": 1 for i in range(CLIENT_SETTINGS_MAX + 1)}}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        errors = response.json()["errors"]
        assert len(errors) == 1
        assert errors[0]["loc"] == ["body", "client_settings"]


class TestUserCurrentEmailChange:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_me_email_change")

    @pytest.fixture
    def new_email(self) -> str:
        """An address of the test's own: the test processes share one Mailpit, and each finds its emails by it."""
        return f"{uuid.uuid4()}@example.com"

    async def test__not_authenticated(self, url: str, new_email: str, async_client: AsyncClient) -> None:
        response = await async_client.post(url, json={"new_email": new_email, "current_password": "testtest"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal__email_free(
        self,
        url: str,
        new_email: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        email_token_manager: EmailTokenManagerPort,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        collect_metrics: MetricsCollector,
    ) -> None:
        response = await async_client.post(
            url,
            json={"new_email": new_email.upper(), "current_password": "testtest"},
        )

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{new_email}"'})
        messages = search_response.json()["messages"]
        assert len(messages) == 1
        assert messages[0]["Subject"] == "Confirm the new email of your MuseFlow account"
        message_response = await mailpit_client.get(f"/api/v1/message/{messages[0]['ID']}")
        link = re.search(r"https://app\.example\.com/email/confirm#token=([\w-]+)", message_response.json()["Text"])
        assert link is not None

        email_token_db = await async_session_db.scalar(
            select(EmailTokenModel).where(EmailTokenModel.user_id == user.id)
        )
        assert email_token_db is not None
        assert email_token_db.purpose == EmailTokenPurpose.EMAIL_CHANGE
        assert email_token_db.email == new_email
        assert email_token_db.token_hash == email_token_manager.hash(link.group(1))
        expires_at = datetime.now(UTC) + timedelta(hours=app_settings.EMAIL_CHANGE_LINK_EXPIRE_HOURS)
        assert expires_at - timedelta(minutes=1) < email_token_db.expires_at <= expires_at
        # The email waits for the link to be opened
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.id == user.id))
        assert user_db is not None
        assert user_db.email == user.email

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "email_change_link",
            "museflow.email.outcome": "sent",
        }

    async def test__nominal__email_taken(
        self,
        url: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        collect_metrics: MetricsCollector,
    ) -> None:
        other_user_db = await UserModelFactory.create_async(email=f"{uuid.uuid4()}@example.com", locale=Locale.FR)

        response = await async_client.post(
            url,
            json={"new_email": other_user_db.email, "current_password": "testtest"},
        )

        # The same answer as for a free address: a change reveals no account
        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        # In the owner's language, not in the one of the account asking
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{other_user_db.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == [
            "Quelqu'un a tenté d'utiliser votre email sur un compte MuseFlow"
        ]
        assert await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.user_id == user.id)) is None

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "email_change_attempt_notice",
            "museflow.email.outcome": "sent",
        }

    async def test__allowed_emails__on_the_list(
        self,
        url: str,
        new_email: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({new_email}))

        response = await async_client.post(url, json={"new_email": new_email.upper(), "current_password": "testtest"})

        assert response.status_code == status.HTTP_202_ACCEPTED
        email_token_db = await async_session_db.scalar(
            select(EmailTokenModel).where(EmailTokenModel.user_id == user.id)
        )
        assert email_token_db is not None

    async def test__allowed_emails__off_the_list(
        self,
        url: str,
        new_email: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        collect_metrics: MetricsCollector,
    ) -> None:
        # A decoy mailbox of the test's own: the test processes share one Mailpit
        decoy_recipient = f"{uuid.uuid4()}@example.com"
        monkeypatch.setattr(smtp_settings, "DECOY_RECIPIENT", decoy_recipient)
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({"allowed@example.com"}))

        response = await async_client.post(url, json={"new_email": new_email, "current_password": "testtest"})

        # The same answer as for an allowed address: a listed user can't move their account off the list, then
        # register its address again
        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json() == {"message": "Check your mailbox to go on"}

        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{decoy_recipient}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == [
            "MuseFlow: an email change to an address that may not register"
        ]
        message_response = await mailpit_client.get(f"/api/v1/message/{messages[0]['ID']}")
        assert new_email not in message_response.json()["Text"]
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{new_email}"'})
        assert search_response.json()["messages_count"] == 0
        assert await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.user_id == user.id)) is None

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "email_change_decoy",
            "museflow.email.outcome": "sent",
        }

    async def test__allowed_emails__off_the_list__email_taken(
        self,
        url: str,
        user: User,
        access_token: str,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        other_user_db = await UserModelFactory.create_async(email=f"{uuid.uuid4()}@example.com", locale=Locale.EN)
        monkeypatch.setattr(app_settings, "REGISTRATION_ALLOWED_EMAILS", frozenset({"allowed@example.com"}))

        response = await async_client.post(
            url,
            json={"new_email": other_user_db.email, "current_password": "testtest"},
        )

        # The owner of an account still learns that someone typed their address
        assert response.status_code == status.HTTP_202_ACCEPTED
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{other_user_db.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == [
            "Someone tried to use your email on a MuseFlow account"
        ]

    # An address of the test's own, as the other tests find their emails in the shared Mailpit
    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__email__unchanged(
        self,
        url: str,
        user: User,
        access_token: str,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"new_email": user.email.upper(), "current_password": "testtest"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"] == "This is already the email of the account"
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        assert search_response.json()["messages"] == []

    async def test__link_replaced(
        self,
        url: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        email_token_manager: EmailTokenManagerPort,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        first_email = f"{uuid.uuid4()}@example.com"
        second_email = f"{uuid.uuid4()}@example.com"

        await async_client.post(url, json={"new_email": first_email, "current_password": "testtest"})
        await async_client.post(url, json={"new_email": second_email, "current_password": "testtest"})

        # One live link per account, whatever the address: the first one no longer opens
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{second_email}"'})
        message_response = await mailpit_client.get(f"/api/v1/message/{search_response.json()['messages'][0]['ID']}")
        link = re.search(r"#token=([\w-]+)", message_response.json()["Text"])
        assert link is not None

        email_tokens_db = await async_session_db.scalars(
            select(EmailTokenModel).where(EmailTokenModel.user_id == user.id)
        )
        assert [(email_token_db.email, email_token_db.token_hash) for email_token_db in email_tokens_db] == [
            (second_email, email_token_manager.hash(link.group(1)))
        ]

    async def test__link_per_account(
        self,
        url: str,
        new_email: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            email=new_email,
            user_id=other_user_db.id,
        )

        response = await async_client.post(url, json={"new_email": new_email, "current_password": "testtest"})

        # Two accounts asking the same address each get their link: the first to open theirs takes it
        assert response.status_code == status.HTTP_202_ACCEPTED
        user_ids = await async_session_db.scalars(
            select(EmailTokenModel.user_id).where(EmailTokenModel.email == new_email)
        )
        assert set(user_ids) == {user.id, other_user_db.id}

    async def test__current_password__wrong(
        self,
        url: str,
        new_email: str,
        user: User,
        access_token: str,
        async_session_db: AsyncSession,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"new_email": new_email, "current_password": "blahblah"})

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert "www-authenticate" not in response.headers
        assert response.json()["detail"] == "Current password is wrong"
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{new_email}"'})
        assert search_response.json()["messages_count"] == 0
        assert await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.user_id == user.id)) is None

    async def test__current_password__missing(
        self,
        url: str,
        new_email: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"new_email": new_email})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    @pytest.mark.parametrize("tight_rate_limits", [{"RATE_LIMIT_ACCOUNT_CHANGE_USER": 1}], indirect=True)
    async def test__current_password__too_many_attempts(
        self,
        url: str,
        new_email: str,
        tight_rate_limits: None,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"new_email": new_email, "current_password": "blahblah"})
        assert response.status_code == status.HTTP_403_FORBIDDEN

        # The right password waits too: the limit is full
        response = await async_client.post(url, json={"new_email": new_email, "current_password": "testtest"})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Retry-After" in response.headers

    @pytest.mark.parametrize("tight_rate_limits", [{"RATE_LIMIT_EMAIL_IP": 10}], indirect=True)
    async def test__rate_limited__recipient_shared_with_register(
        self,
        url: str,
        new_email: str,
        tight_rate_limits: None,
        access_token: str,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        await async_client.post(app.url_path_for("user_register"), json={"email": new_email, "locale": "en"})
        await async_client.post(url, json={"new_email": new_email, "current_password": "testtest"})

        # A mailbox gets a few emails an hour, whichever route sends them
        response = await async_client.post(url, json={"new_email": new_email, "current_password": "testtest"})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{new_email}"'})
        assert search_response.json()["messages_count"] == 2

    async def test__rate_limited__ip_shared_with_register(
        self,
        url: str,
        tight_rate_limits: None,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await async_client.post(
            app.url_path_for("user_register"), json={"email": f"{uuid.uuid4()}@example.com", "locale": "en"}
        )
        await async_client.post(
            url,
            json={"new_email": f"{uuid.uuid4()}@example.com", "current_password": "testtest"},
        )

        response = await async_client.post(
            url,
            json={"new_email": f"{uuid.uuid4()}@example.com", "current_password": "testtest"},
        )

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Retry-After" in response.headers

    @pytest.mark.parametrize("taken", [False, True], ids=["free", "taken"])
    async def test__email_not_sent(
        self,
        url: str,
        new_email: str,
        taken: bool,
        access_token: str,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        if taken:
            await UserModelFactory.create_async(email=new_email)
        # Nothing listens on port 1: the connection is refused at once
        monkeypatch.setattr(smtp_settings, "PORT", 1)

        response = await async_client.post(url, json={"new_email": new_email, "current_password": "testtest"})

        # The same failure whether the address is taken or not
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["detail"] == "The email could not be sent: try again later"


class TestUserCurrentEmailChangeConfirm:
    TOKEN: Final[str] = "the-secret-of-the-link"

    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_me_email_confirm")

    @pytest.fixture
    async def email_token(
        self,
        request: pytest.FixtureRequest,
        user: User,
        email_token_manager: EmailTokenManagerPort,
    ) -> EmailToken:
        params = getattr(request, "param", {})
        params.setdefault("purpose", EmailTokenPurpose.EMAIL_CHANGE)
        params.setdefault("email", f"{uuid.uuid4()}@example.com")
        params.setdefault("user_id", user.id)
        params.setdefault("token_hash", email_token_manager.hash(self.TOKEN))

        email_token_db = await EmailTokenModelFactory.create_async(**params)
        return email_token_db.to_entity()

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__nominal(
        self,
        url: str,
        user: User,
        user_session: UserSession,
        email_token: EmailToken,
        async_session_db: AsyncSession,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
        collect_metrics: MetricsCollector,
    ) -> None:
        reset_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.PASSWORD_RESET,
            email=user.email,
        )
        await UserIdentityModelFactory.create_async(user_id=user.id)

        # No access token: the link often opens on another device
        response = await async_client.post(url, json={"token": self.TOKEN})

        assert response.status_code == status.HTTP_204_NO_CONTENT
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.id == user.id))
        assert user_db is not None
        assert user_db.email == email_token.email
        assert user_db.hashed_password == user.hashed_password
        # The password did not change: the sessions go on
        session_ids = await async_session_db.scalars(
            select(UserSessionModel.id).where(UserSessionModel.user_id == user.id)
        )
        assert set(session_ids) == {user_session.id}
        # The Google account of the former address no longer logs in
        identity_stmt = select(UserIdentityModel).where(UserIdentityModel.user_id == user.id)
        assert await async_session_db.scalar(identity_stmt) is None
        # The link opens once, and a reset link sent to the former address no longer opens
        email_token_ids = await async_session_db.scalars(
            select(EmailTokenModel.id).where(EmailTokenModel.id.in_([email_token.id, reset_token_db.id]))
        )
        assert list(email_token_ids) == []
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == ["The email of your MuseFlow account changed"]
        message_response = await mailpit_client.get(f"/api/v1/message/{messages[0]['ID']}")
        assert email_token.email not in message_response.json()["Text"]

        [email_sent] = collect_metrics()["museflow.email.sent"]
        assert isinstance(email_sent, NumberDataPoint)
        assert email_sent.value == 1
        assert email_sent.attributes == {
            "museflow.email.purpose": "email_change_notice",
            "museflow.email.outcome": "sent",
        }

    @pytest.mark.parametrize(
        ("email_token", "token"),
        [
            ({}, "another-secret"),
            ({"expires_at": datetime.now(UTC) - timedelta(minutes=1)}, TOKEN),
            ({"purpose": EmailTokenPurpose.REGISTRATION, "user_id": None}, TOKEN),
        ],
        ids=["unknown", "expired", "other_purpose"],
        indirect=["email_token"],
    )
    async def test__token__invalid(
        self,
        url: str,
        user: User,
        email_token: EmailToken,
        token: str,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"token": token})

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["detail"] == "Invalid or expired link"
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.id == user.id))
        assert user_db is not None
        assert user_db.email == user.email

    async def test__token__used_twice(self, url: str, email_token: EmailToken, async_client: AsyncClient) -> None:
        await async_client.post(url, json={"token": self.TOKEN})

        response = await async_client.post(url, json={"token": self.TOKEN})

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["detail"] == "Invalid or expired link"

    @pytest.mark.parametrize("user", [{"is_active": False}], indirect=True)
    async def test__user__inactive(
        self,
        url: str,
        user: User,
        email_token: EmailToken,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"token": self.TOKEN})

        # Deactivated since the link was sent: nothing changes, the link is used up all the same
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"] == "User account is inactive"
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.id == user.id))
        assert user_db is not None
        assert user_db.email == user.email
        assert (
            await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.id == email_token.id)) is None
        )

    async def test__email_taken_meanwhile(
        self,
        url: str,
        user: User,
        email_token: EmailToken,
        async_session_db: AsyncSession,
        async_client: AsyncClient,
    ) -> None:
        await UserModelFactory.create_async(email=email_token.email)

        response = await async_client.post(url, json={"token": self.TOKEN})

        # Only the owner of the new mailbox sees it: it reveals nothing
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "Email already registered"
        user_db = await async_session_db.scalar(select(UserModel).where(UserModel.id == user.id))
        assert user_db is not None
        assert user_db.email == user.email
        assert (
            await async_session_db.scalar(select(EmailTokenModel).where(EmailTokenModel.id == email_token.id)) is None
        )


class TestUserCurrentPasswordUpdate:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_me_password_update")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.put(url, json={"current_password": "testtest", "new_password": "blahblah"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("user", [{"email": f"{uuid.uuid4()}@example.com"}], indirect=True)
    async def test__nominal(
        self,
        url: str,
        async_session_db: AsyncSession,
        user: User,
        user_session: UserSession,
        access_token: str,
        password_hasher: PasswordHasherPort,
        mailpit_client: httpx.AsyncClient,
        async_client: AsyncClient,
    ) -> None:
        await UserSessionModelFactory.create_async(user_id=user.id)
        email_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.PASSWORD_RESET,
            email=user.email,
        )
        email_change_token_db = await EmailTokenModelFactory.create_async(
            purpose=EmailTokenPurpose.EMAIL_CHANGE,
            user_id=user.id,
        )

        response = await async_client.put(url, json={"current_password": "testtest", "new_password": "blahblah"})

        assert response.status_code == status.HTTP_204_NO_CONTENT
        user_db = await async_session_db.get(UserModel, user.id)
        assert user_db is not None
        assert user_db.hashed_password is not None
        assert await password_hasher.verify("blahblah", user_db.hashed_password) is True
        assert user_db.email == user.email
        # The other sessions end, the one asking stays logged in
        session_ids = await async_session_db.scalars(
            select(UserSessionModel.id).where(UserSessionModel.user_id == user.id)
        )
        assert set(session_ids) == {user_session.id}
        # A reset link read by someone else no longer opens, nor an email change whoever knew the password asked
        email_token_ids = await async_session_db.scalars(
            select(EmailTokenModel.id).where(EmailTokenModel.id.in_([email_token_db.id, email_change_token_db.id]))
        )
        assert list(email_token_ids) == []
        response = await async_client.get(app.url_path_for("user_me_get"))
        assert response.status_code == status.HTTP_200_OK
        search_response = await mailpit_client.get("/api/v1/search", params={"query": f'to:"{user.email}"'})
        messages = search_response.json()["messages"]
        assert [message["Subject"] for message in messages] == ["Your MuseFlow password changed"]

    async def test__current_password__wrong(
        self,
        url: str,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.put(url, json={"current_password": "blahblah", "new_password": "othertest"})

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"] == "Current password is wrong"
        user_db = await async_session_db.get(UserModel, user.id)
        assert user_db is not None
        assert user_db.hashed_password == user.hashed_password

    async def test__new_password__unchanged(
        self,
        url: str,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.put(url, json={"current_password": "testtest", "new_password": "testtest"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        errors = response.json()["errors"]
        assert [(error["loc"], error["msg"]) for error in errors] == [
            (["body", "new_password"], "Value error, The new password is the current one")
        ]
        assert "testtest" not in response.text
        user_db = await async_session_db.get(UserModel, user.id)
        assert user_db is not None
        assert user_db.hashed_password == user.hashed_password

    async def test__invalid__passwords_not_echoed(
        self, url: str, access_token: str, async_client: AsyncClient
    ) -> None:
        response = await async_client.put(url, json={"current_password": "Kw3#current", "new_password": "Zq7!x"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["errors"][0]["loc"] == ["body", "new_password"]
        assert "Zq7!x" not in response.text
        assert "Kw3#current" not in response.text


class TestUserCurrentPushPublicKey:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_me_push_public_key_get")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "public_key": "BKJ6Nej50-Yn19z_K7QaSk47m-9mx09knjFLELYBSReTY6J_q5mUcHy8SJt7AZdlqJK9VWhqq7cnLQ7nl9S7AXs"
        }

    async def test__not_configured(
        self,
        push_not_configured: None,
        url: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.get(url)
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["code"] == "push_not_configured"


class TestUserCurrentPushSubscriptionSet:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_me_push_subscription_set")

    @pytest.fixture
    def payload(self) -> dict[str, Any]:
        """The JSON of a browser's `PushSubscription`."""
        return {
            "endpoint": "https://push.example.com/send/device-1",
            "expirationTime": None,
            "keys": {
                "p256dh": "BHDIYowqFPYYVAfc8CnrycNXSlI7yJPh1754oDTVdxLgD9AcYllC4GZbygYs0FwOQpMVFiekmVCa4zDpVLkUIxU",
                "auth": "xJ5pyFBvhBQJ3htGJY_dAg",
            },
        }

    async def test__not_authenticated(self, url: str, payload: dict[str, Any], async_client: AsyncClient) -> None:
        response = await async_client.put(url, json=payload)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user_session: UserSession,
        url: str,
        payload: dict[str, Any],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.put(url, json=payload)
        assert response.status_code == status.HTTP_204_NO_CONTENT

        # As the client does each time it opens
        response = await async_client.put(url, json=payload)
        assert response.status_code == status.HTTP_204_NO_CONTENT

        subscription_db = (await async_session_db.execute(select(UserPushSubscriptionModel))).scalar_one()
        assert subscription_db.session_id == user_session.id
        assert subscription_db.endpoint == payload["endpoint"]
        assert subscription_db.p256dh == payload["keys"]["p256dh"]
        assert subscription_db.auth == payload["keys"]["auth"]

    async def test__logout(
        self,
        async_session_db: AsyncSession,
        url: str,
        payload: dict[str, Any],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.put(url, json=payload)
        assert response.status_code == status.HTTP_204_NO_CONTENT

        response = await async_client.post(app.url_path_for("user_logout"))
        assert response.status_code == status.HTTP_204_NO_CONTENT

        assert (await async_session_db.execute(select(UserPushSubscriptionModel.id))).all() == []

    async def test__endpoint_refused(
        self,
        url: str,
        payload: dict[str, Any],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        payload["endpoint"] = "http://127.0.0.1:5432/secret-path"

        response = await async_client.put(url, json=payload)
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["code"] == "push_endpoint_refused"
        assert "secret-path" not in response.text

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            pytest.param("p256dh", "B" + "A" * 86, id="p256dh__off_the_curve"),
            pytest.param("p256dh", "BHDIYowq", id="p256dh__too_short"),
            pytest.param("auth", "xJ5pyFBvhBQJ3htGJY_dAg==", id="auth__padded"),
        ],
    )
    async def test__keys__invalid(
        self,
        name: str,
        value: str,
        url: str,
        payload: dict[str, Any],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        payload["keys"][name] = value

        response = await async_client.put(url, json=payload)
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["code"] == "validation_error"
        assert [error["loc"] for error in response.json()["errors"]] == [["body", "keys", name]]
        assert value not in response.text

    async def test__not_configured(
        self,
        push_not_configured: None,
        url: str,
        payload: dict[str, Any],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.put(url, json=payload)
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["code"] == "push_not_configured"


class TestUserCurrentPushSubscriptionDelete:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("user_me_push_subscription_delete")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.delete(url)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        push_not_configured: None,
        async_session_db: AsyncSession,
        user_session: UserSession,
        url: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        # Also once the operator turned push off
        await UserPushSubscriptionModelFactory.create_async(session_id=user_session.id)

        response = await async_client.delete(url)
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert (await async_session_db.execute(select(UserPushSubscriptionModel.id))).all() == []

        response = await async_client.delete(url)
        assert response.status_code == status.HTTP_204_NO_CONTENT


class TestUserCurrentDelete:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        payload: dict[str, Any] = {"current_password": "testtest"}
        url = app.url_path_for("user_me_get")

        response = await async_client.request("DELETE", url, json=payload)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__delete(
        self,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        payload: dict[str, Any] = {"current_password": "testtest"}
        url = app.url_path_for("user_me_get")

        response = await async_client.request("DELETE", url, json=payload)
        assert response.status_code == status.HTTP_204_NO_CONTENT

        stmt = select(UserModel).where(UserModel.id == user.id)
        result = await async_session_db.execute(stmt)
        user_db = result.scalar_one_or_none()
        assert user_db is None

    async def test__current_password__wrong(
        self,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        payload: dict[str, Any] = {"current_password": "blahblah"}
        url = app.url_path_for("user_me_get")

        response = await async_client.request("DELETE", url, json=payload)
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json()["detail"] == "Current password is wrong"

        stmt = select(UserModel).where(UserModel.id == user.id)
        assert (await async_session_db.execute(stmt)).scalar_one_or_none() is not None

    async def test__current_password__missing(self, access_token: str, async_client: AsyncClient) -> None:
        url = app.url_path_for("user_me_get")

        response = await async_client.delete(url)
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    @pytest.mark.parametrize("tight_rate_limits", [{"RATE_LIMIT_ACCOUNT_CHANGE_USER": 1}], indirect=True)
    async def test__current_password__too_many_attempts(
        self,
        tight_rate_limits: None,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("user_me_get")
        payload: dict[str, Any] = {"current_password": "blahblah"}
        response = await async_client.request("DELETE", url, json=payload)
        assert response.status_code == status.HTTP_403_FORBIDDEN

        # The limit is shared with the account changes: the right password waits too
        payload["current_password"] = "testtest"
        response = await async_client.request("DELETE", url, json=payload)
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
