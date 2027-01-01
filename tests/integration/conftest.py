import io
import os
import re
import uuid
from collections.abc import AsyncGenerator
from collections.abc import Iterable
from collections.abc import Iterator
from concurrent.futures import Executor
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from pydantic import HttpUrl
from pydantic import SecretStr

from sqlalchemy import URL
from sqlalchemy import event
from sqlalchemy import make_url
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import ORMExecuteState

import jwt
import pytest
from kombu import Connection
from kombu import Queue
from obstore.store import S3Store
from redis.asyncio import Redis
from rich.console import Console
from tenacity import stop_after_attempt

from museflow.application.inputs.auth import OAuthProviderUserTokenCreateInput
from museflow.application.inputs.auth import OAuthProviderUserTokenUpdateInput
from museflow.application.inputs.user import UserCreateInput
from museflow.application.inputs.user import UserUpdateInput
from museflow.application.ports.archive import ArchivePort
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.repositories.auth import OAuthProviderStateRepository
from museflow.application.ports.repositories.auth import OAuthProviderTokenRepository
from museflow.application.ports.repositories.blacklist import BlacklistRepository
from museflow.application.ports.repositories.llm import LLMBudgetRepository
from museflow.application.ports.repositories.llm import LLMUsageRepository
from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.application.ports.repositories.taste import TasteProfileRepository
from museflow.application.ports.repositories.track import TrackRepository
from museflow.application.ports.repositories.track_play import TrackPlayRepository
from museflow.application.ports.repositories.track_skip import TrackSkipRepository
from museflow.application.ports.repositories.users import UserIdentityRepository
from museflow.application.ports.repositories.users import UserPushSubscriptionRepository
from museflow.application.ports.repositories.users import UserRepository
from museflow.application.ports.repositories.users import UserSessionRepository
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.security import StateTokenGeneratorPort
from museflow.application.ports.security import TokenCipherPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.auth import OAuthProviderState
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import ReasoningEffort
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.auth import OAuthProviderTokenPayload
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.domain.value_objects.taste import DiscoveryArtistStrategy
from museflow.infrastructure.adapters.advisors.openrouter.client import OpenRouterAdvisorAdapter
from museflow.infrastructure.adapters.common.llm.client import OpenRouterClient
from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.adapters.database.repositories.auth import OAuthProviderStateSQLRepository
from museflow.infrastructure.adapters.database.repositories.auth import OAuthProviderTokenSQLRepository
from museflow.infrastructure.adapters.database.repositories.blacklist import BlacklistSQLRepository
from museflow.infrastructure.adapters.database.repositories.llm import LLMBudgetSQLRepository
from museflow.infrastructure.adapters.database.repositories.llm import LLMUsageSQLRepository
from museflow.infrastructure.adapters.database.repositories.playlist import PlaylistSQLRepository
from museflow.infrastructure.adapters.database.repositories.taste import TasteProfileSQLRepository
from museflow.infrastructure.adapters.database.repositories.track import TrackSQLRepository
from museflow.infrastructure.adapters.database.repositories.track_play import TrackPlaySQLRepository
from museflow.infrastructure.adapters.database.repositories.track_skip import TrackSkipSQLRepository
from museflow.infrastructure.adapters.database.repositories.users import UserIdentitySQLRepository
from museflow.infrastructure.adapters.database.repositories.users import UserPushSubscriptionSQLRepository
from museflow.infrastructure.adapters.database.repositories.users import UserSessionSQLRepository
from museflow.infrastructure.adapters.database.repositories.users import UserSQLRepository
from museflow.infrastructure.adapters.database.unit_of_work import SQLUnitOfWork
from museflow.infrastructure.adapters.enrichers.openrouter.client import OpenRouterTrackEnricherAdapter
from museflow.infrastructure.adapters.profilers.openrouter.client import OpenRouterTasteProfileAdapter
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter
from museflow.infrastructure.adapters.providers.spotify.catalog import SpotifyCatalogAdapter
from museflow.infrastructure.adapters.providers.spotify.history import SpotifyStreamingHistoryAdapter
from museflow.infrastructure.adapters.providers.spotify.library import SpotifyLibraryAdapter
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.session import SpotifyOAuthSessionClient
from museflow.infrastructure.adapters.providers.spotify.token import SpotifyAppToken
from museflow.infrastructure.adapters.push.web_push import WebPushNotificationSender
from museflow.infrastructure.adapters.security import AesSivTokenCipher
from museflow.infrastructure.adapters.security import Argon2PasswordHasher
from museflow.infrastructure.adapters.security import JwtAccessTokenManager
from museflow.infrastructure.adapters.security import Sha256RefreshTokenManager
from museflow.infrastructure.adapters.security import SystemStateTokenGenerator
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.adapters.storage.s3 import S3FileStorage
from museflow.infrastructure.entrypoints.api.dependencies import get_auth_rate_limits
from museflow.infrastructure.entrypoints.wiring import Wiring
from museflow.infrastructure.entrypoints.worker.const import BATCH_QUEUE
from museflow.infrastructure.entrypoints.worker.main import celery_app
from museflow.infrastructure.resources.postgresql import create_session_factory
from museflow.infrastructure.resources.redis import create_redis_client_from_settings
from museflow.infrastructure.resources.s3 import create_s3_store_from_settings
from museflow.infrastructure.settings.app import app_settings
from museflow.infrastructure.settings.broker import broker_settings
from museflow.infrastructure.settings.database import database_settings
from museflow.infrastructure.settings.google import google_settings
from museflow.infrastructure.settings.openrouter import LLMSettings
from museflow.infrastructure.settings.openrouter import openrouter_settings
from museflow.infrastructure.settings.redis import redis_settings
from museflow.infrastructure.settings.spotify import spotify_settings

from tests.integration.factories.models.auth import AuthProviderStateModelFactory
from tests.integration.factories.models.base import BaseModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.integration.factories.models.user import UserSessionModelFactory
from tests.integration.utils.wiremock import WireMockContext
from tests.unit.factories.entities.taste import TasteProfileFactory
from tests.unit.factories.inputs.auth import OAuthProviderUserTokenCreateInputFactory
from tests.unit.factories.inputs.auth import OAuthProviderUserTokenUpdateInputFactory
from tests.unit.factories.inputs.user import UserCreateInputFactory
from tests.unit.factories.inputs.user import UserUpdateInputFactory
from tests.unit.factories.value_objects.auth import OAuthProviderTokenPayloadFactory
from tests.unit.factories.value_objects.discovery import DiscoveryArtistStrategyFactory


def _populate_existing(orm_execute_state: ORMExecuteState) -> None:
    if orm_execute_state.is_select:
        orm_execute_state.update_execution_options(populate_existing=True)


@pytest.fixture(scope="session")
def admin_database_url() -> URL:
    """The URL of the database the settings name, where the test databases are created; its repr masks the password."""
    if database_settings.URI is None or not database_settings.URI.get_secret_value().path:
        pytest.exit("Missing DATABASE_URI env var (or composites)", 1)

    return make_url(str(database_settings.URI.get_secret_value()))


@pytest.fixture(scope="session")
def test_db_name(worker_id: str, admin_database_url: URL) -> str:
    basename = re.sub(r"[^a-z0-9_]", "_", admin_database_url.database or "")
    return f"test_{basename}" if worker_id == "master" else f"test_{basename}_{worker_id}"


@pytest.fixture(scope="session")
async def create_test_database(
    anyio_backend: str,
    admin_database_url: URL,
    test_db_name: str,
) -> AsyncGenerator[None]:
    """
    Creates a dedicated test database at the start of the session and drops it at the end.

    This fixture operates in AUTOCOMMIT mode to allow CREATE/DROP DATABASE commands.
    It ensures tests run in a clean, isolated environment separate from development/production DBs.
    """

    # Establish a connection to the current DB with admin role.
    async_engine_admin: AsyncEngine = create_async_engine(url=admin_database_url, isolation_level="AUTOCOMMIT")

    # Then drop/create test database
    async with async_engine_admin.connect() as async_conn:
        await async_conn.execute(text(f"DROP DATABASE IF EXISTS {test_db_name}"))
        await async_conn.execute(text(f"CREATE DATABASE {test_db_name}"))

    yield

    # Finally drop the test database
    async with async_engine_admin.connect() as async_conn:
        await async_conn.execute(text(f"DROP DATABASE IF EXISTS {test_db_name}"))

    await async_engine_admin.dispose()


@pytest.fixture(scope="session")
async def async_engine(
    create_test_database: None,
    admin_database_url: URL,
    test_db_name: str,
) -> AsyncGenerator[AsyncEngine]:
    async_engine = create_async_engine(url=admin_database_url.set(database=test_db_name))

    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield async_engine

    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await async_engine.dispose()


@pytest.fixture(scope="session")
def database_uri(async_engine: AsyncEngine) -> str:
    """The URI of the test database, its password included: for a process of its own (a Celery worker)."""
    return async_engine.url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def async_session_factory(async_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """The application's session factory, on the test database."""
    return create_session_factory(async_engine)


@pytest.fixture(scope="function")
async def async_session_trans(
    async_session_factory: async_sessionmaker[AsyncSession],
    async_engine: AsyncEngine,
) -> AsyncGenerator[AsyncSession]:
    """
    Provides an async session for tests requiring explicit transaction commits.

    Use this fixture ONLY when testing logic that calls `session.commit()` directly
    (e.g., Use Cases that must persist data).

    Behavior:
        - Yields a session.
        - Commits data to the DB.
        - Cleans up via TRUNCATE after the test (slower than rollback).
    """
    async with async_session_factory() as async_session_db:
        # Attach active session on DB factories first.
        BaseModelFactory.__async_session__ = async_session_db

        # Then yield the DB connection.
        yield async_session_db

        # Cleanup after test
        await async_session_db.close()

        # Truncate all tables
        async with async_engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                await conn.execute(text(f"TRUNCATE TABLE {table.name} RESTART IDENTITY CASCADE"))


@pytest.fixture(scope="function", autouse=True)
async def async_session_db(
    async_engine: AsyncEngine,
    async_session_factory: async_sessionmaker[AsyncSession],
    request: pytest.FixtureRequest,
) -> AsyncGenerator[AsyncSession | None]:
    """
    Provides the default async session wrapped in a transaction that rolls back.

    This is the standard fixture for 99% of tests. It allows code to "commit" (flush),
    but ultimately rolls back the entire transaction at the end of the test function.

    Behavior:
        - Faster than `async_session_trans` (no disk writes/truncate).
        - Monkeypatches `session.commit` to `session.flush`.
    """
    # Check if the conflicting fixture is requested for this test
    if "async_session_trans" in request.fixturenames:
        yield None
        return

    async with async_engine.connect() as conn:
        # Begin a non-ORM transaction
        transaction = await conn.begin()

        # Create a session explicitly bound to this connection
        async with async_session_factory(bind=conn) as async_session:
            # Inject session into Polyfactory
            BaseModelFactory.__async_session__ = async_session

            # Monkeypatch commit to flush.
            # This ensures that when the API or CLI calls 'await session.commit()',
            # it only sends the SQL (flush) but DOES NOT close the transaction.
            # The data is visible to subsequent selects in the test, but
            # allows the rollback below to still work.
            async_session.commit = async_session.flush  # type: ignore[method-assign]

            # Code under test writes through its own sessions (units of work): reload rows on every SELECT so the
            # test session never serves an object it cached before those writes.
            event.listen(async_session.sync_session, "do_orm_execute", _populate_existing)

            yield async_session

        # Rollback the transaction
        await transaction.rollback()


# --- Redis ---


@pytest.fixture(scope="session")
def redis_key_prefix(worker_id: str) -> Iterator[str]:
    """The key prefix of the test process, for the session.

    Its own keys: no other process (the stack of `make up`, another xdist process) reads or counts its hits.
    """
    prefix = f"test_museflow_{worker_id}"

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(redis_settings, "KEY_PREFIX", prefix)
        yield prefix


@pytest.fixture
async def redis_client(redis_key_prefix: str) -> AsyncGenerator[Redis]:
    """A Redis client whose keys are deleted after the test: a test never counts the hits of the one before.

    A key left by an interrupted session expires on its own.
    """
    client = create_redis_client_from_settings()

    yield client

    async for key in client.scan_iter(match=f"{redis_key_prefix}:*"):
        await client.delete(key)
    await client.aclose()


@pytest.fixture
async def unavailable_redis_client() -> AsyncGenerator[Redis]:
    """A client of a Redis that doesn't exist: nothing listens on port 1, the connection is refused at once."""
    client = Redis(host="127.0.0.1", port=1, socket_connect_timeout=1)

    yield client

    await client.aclose()


@pytest.fixture
def rate_limiter(wiring: Wiring) -> RateLimiterPort:
    return wiring.build_rate_limiter()


@pytest.fixture
def album_cover_cache(wiring: Wiring) -> AlbumCoverCachePort:
    return wiring.build_album_cover_cache()


@pytest.fixture
def job_progress_cache(wiring: Wiring) -> JobProgressCachePort:
    return wiring.build_job_progress_cache()


@pytest.fixture
def auth_rate_limits() -> RateLimits:
    return get_auth_rate_limits()


# --- Broker ---


@pytest.fixture(scope="session")
def broker_url(worker_id: str) -> Iterator[str]:
    """The URL of a RabbitMQ virtual host of the test process, created for the session.

    Its own queues: no other worker (the one of `make up`, the one of another xdist process) takes its tasks.
    """
    url = urlsplit(str(broker_settings.URL.get_secret_value()))  # type: ignore[union-attr]
    vhost = f"test_museflow_{worker_id}"
    test_url = url._replace(path=f"/{vhost}").geturl()

    with httpx.Client(
        base_url=os.environ["BROKER_MANAGEMENT_URL"],
        auth=(url.username or "", url.password or ""),
    ) as management:
        # A virtual host left by an interrupted session would still hold its messages
        management.delete(f"/api/vhosts/{vhost}")
        management.put(f"/api/vhosts/{vhost}").raise_for_status()
        management.put(
            f"/api/permissions/{vhost}/{url.username}",
            json={"configure": ".*", "write": ".*", "read": ".*"},
        ).raise_for_status()

        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setattr(celery_app.conf, "broker_url", test_url)
            yield test_url

        management.delete(f"/api/vhosts/{vhost}").raise_for_status()


@pytest.fixture
def broker_connection(broker_url: str) -> Iterator[Connection]:
    with celery_app.connection_for_write() as connection:
        yield connection


@pytest.fixture
def batch_queue(broker_connection: Connection) -> Queue:
    """The batch queue of the test virtual host, emptied: a test reads only the messages it published."""
    queue = BATCH_QUEUE(broker_connection.default_channel)
    queue.declare()
    queue.purge()
    return queue


# --- Mailpit ---


@pytest.fixture
async def mailpit_client() -> AsyncGenerator[httpx.AsyncClient]:
    """A client of the API of Mailpit, where the tests' emails land: each test sends to addresses of its own, as the
    test processes share it."""
    async with httpx.AsyncClient(base_url=os.environ["MAILPIT_API_URL"]) as client:
        yield client


@pytest.fixture
def user_notifier(wiring: Wiring) -> UserNotifierPort:
    return wiring.build_user_notifier()


# --- Security impl ---


@pytest.fixture
def password_hashing_executor() -> Iterator[Executor]:
    executor = ThreadPoolExecutor(max_workers=app_settings.PASSWORD_HASHING_THREADS)
    yield executor
    executor.shutdown()


@pytest.fixture
def password_hasher(password_hashing_executor: Executor) -> PasswordHasherPort:
    return Argon2PasswordHasher(password_hashing_executor)


@pytest.fixture
def access_token_manager() -> AccessTokenManagerPort:
    return get_access_token_manager()


@pytest.fixture
def refresh_token_manager() -> RefreshTokenManagerPort:
    return Sha256RefreshTokenManager()


@pytest.fixture
def email_token_manager(wiring: Wiring) -> EmailTokenManagerPort:
    return wiring.build_email_token_manager()


@pytest.fixture
def state_token_generator() -> StateTokenGeneratorPort:
    return get_state_token_generator()


@pytest.fixture
def token_cipher() -> TokenCipherPort:
    return get_token_cipher()


# --- Repository impl ---


@pytest.fixture
def user_repository(async_session_db: AsyncSession) -> UserRepository:
    return UserSQLRepository(async_session_db)


@pytest.fixture
def user_identity_repository(async_session_db: AsyncSession) -> UserIdentityRepository:
    return UserIdentitySQLRepository(async_session_db)


@pytest.fixture
def user_session_repository(async_session_db: AsyncSession) -> UserSessionRepository:
    return UserSessionSQLRepository(async_session_db)


@pytest.fixture
def user_push_subscription_repository(async_session_db: AsyncSession) -> UserPushSubscriptionRepository:
    return UserPushSubscriptionSQLRepository(async_session_db)


@pytest.fixture
def auth_state_repository(async_session_db: AsyncSession) -> OAuthProviderStateRepository:
    return OAuthProviderStateSQLRepository(async_session_db)


@pytest.fixture
def auth_token_repository(
    async_session_db: AsyncSession, token_cipher: TokenCipherPort
) -> OAuthProviderTokenRepository:
    return OAuthProviderTokenSQLRepository(async_session_db, token_cipher)


@pytest.fixture
def track_repository(async_session_db: AsyncSession) -> TrackRepository:
    return TrackSQLRepository(async_session_db)


@pytest.fixture
def track_play_repository(async_session_db: AsyncSession) -> TrackPlayRepository:
    return TrackPlaySQLRepository(async_session_db)


@pytest.fixture
def track_skip_repository(async_session_db: AsyncSession) -> TrackSkipRepository:
    return TrackSkipSQLRepository(async_session_db)


@pytest.fixture
def taste_profile_repository(async_session_db: AsyncSession) -> TasteProfileRepository:
    return TasteProfileSQLRepository(async_session_db)


@pytest.fixture
def blacklist_repository(async_session_db: AsyncSession) -> BlacklistRepository:
    return BlacklistSQLRepository(async_session_db)


@pytest.fixture
def playlist_repository(async_session_db: AsyncSession) -> PlaylistRepository:
    return PlaylistSQLRepository(async_session_db)


@pytest.fixture
def llm_usage_repository(async_session_db: AsyncSession) -> LLMUsageRepository:
    return LLMUsageSQLRepository(async_session_db)


@pytest.fixture
def llm_budget_repository(async_session_db: AsyncSession) -> LLMBudgetRepository:
    return LLMBudgetSQLRepository(async_session_db)


@pytest.fixture
def uow_session_factory(
    async_session_db: AsyncSession | None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> async_sessionmaker[AsyncSession]:
    """Session factory for the units of work, on the test database.

    With the default session, each block runs in a savepoint of the test transaction: its commit is visible to the
    test and still rolled back at the end. With `async_session_trans`, blocks really commit.
    """
    if async_session_db is None:
        return async_session_factory

    return async_sessionmaker(
        bind=async_session_db.bind,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
        autoflush=False,
    )


@pytest.fixture
def uow(uow_session_factory: async_sessionmaker[AsyncSession], token_cipher: TokenCipherPort) -> UnitOfWorkPort:
    return SQLUnitOfWork(uow_session_factory, token_cipher)


@pytest.fixture
def wiring(
    uow_session_factory: async_sessionmaker[AsyncSession],
    redis_client: Redis,
    password_hashing_executor: Executor,
) -> Wiring:
    """The wiring of the entrypoints, on the test database and the Redis keys of the test process."""
    return Wiring(uow_session_factory, redis_client, password_hashing_executor)


# --- File storage impl ---


@pytest.fixture(autouse=True)
def file_storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Roots the file storage in the test's own directory, never in the repository."""
    directory = tmp_path / "storage"
    monkeypatch.setattr(app_settings, "FILE_STORAGE_DIR", directory)
    return directory


@pytest.fixture
def file_storage(file_storage_dir: Path) -> LocalFileStorage:
    return LocalFileStorage(root=file_storage_dir)


@pytest.fixture
def s3_store() -> S3Store:
    """The bucket of Garage, under a prefix of the test's own: a cleanup reaches no file of another test."""
    store = create_s3_store_from_settings()
    return S3Store(
        prefix=f"test-{uuid.uuid4()}",
        config=store.config,
        client_options=store.client_options,
        retry_config=store.retry_config,
    )


@pytest.fixture
def unavailable_s3_store(s3_store: S3Store) -> S3Store:
    """A service that doesn't exist: nothing listens on port 1, the connection is refused at once."""
    return S3Store(
        config={**s3_store.config, "endpoint": "http://127.0.0.1:1"},
        client_options=s3_store.client_options,
        retry_config={"max_retries": 0},
    )


@pytest.fixture
def s3_file_storage(s3_store: S3Store) -> S3FileStorage:
    return S3FileStorage(s3_store)


# --- Archive impl ---


@pytest.fixture
def archive_reader(wiring: Wiring) -> ArchivePort:
    """The zip adapter within the caps of the settings."""
    return wiring.build_archive_reader()


# --- Entity factories ---


@pytest.fixture
def user_create_in(request: pytest.FixtureRequest) -> UserCreateInput:
    return UserCreateInputFactory.build(**getattr(request, "param", {}))


@pytest.fixture
def user_update_in(request: pytest.FixtureRequest) -> UserUpdateInput:
    return UserUpdateInputFactory.build(**getattr(request, "param", {}))


@pytest.fixture
def token_payload(request: pytest.FixtureRequest) -> OAuthProviderTokenPayload:
    return OAuthProviderTokenPayloadFactory.build(**getattr(request, "param", {}))


@pytest.fixture
def auth_token_create() -> OAuthProviderUserTokenCreateInput:
    return OAuthProviderUserTokenCreateInputFactory.build()


@pytest.fixture
def auth_token_update() -> OAuthProviderUserTokenUpdateInput:
    return OAuthProviderUserTokenUpdateInputFactory.build()


@pytest.fixture
def taste_profile() -> TasteProfile:
    return TasteProfileFactory.build()


# --- Value objects ---


@pytest.fixture
def discovery_artist_strategy(request: pytest.FixtureRequest) -> DiscoveryArtistStrategy:
    return DiscoveryArtistStrategyFactory.build(**getattr(request, "param", {}))


# --- Models DB factories ---


@pytest.fixture
async def user(request: pytest.FixtureRequest) -> User:
    user_db = await UserModelFactory.create_async(**getattr(request, "param", {}))
    return user_db.to_entity()


@pytest.fixture
async def user_session(request: pytest.FixtureRequest, user: User) -> UserSession:
    params = getattr(request, "param", {})
    params.setdefault("user_id", user.id)

    user_session_db = await UserSessionModelFactory.create_async(**params)
    return user_session_db.to_entity()


@pytest.fixture
async def auth_state(request: pytest.FixtureRequest, user: User) -> OAuthProviderState:
    params = getattr(request, "param", {})
    params.setdefault("user_id", user.id)

    auth_state_db = await AuthProviderStateModelFactory.create_async(**params)
    return auth_state_db.to_entity()


@pytest.fixture
async def auth_token(request: pytest.FixtureRequest, user: User, uow: UnitOfWorkPort) -> OAuthProviderUserToken:
    params = getattr(request, "param", {})
    user_id = params.pop("user_id", user.id)
    provider = params.pop("provider", MusicProvider.SPOTIFY)
    params.setdefault("token_expires_at", datetime.now(UTC) + timedelta(days=5))

    # Saved by the repository, which encrypts the tokens as in production: a row the factory wrote would not decrypt
    async with uow:
        auth_token = await uow.auth_tokens.upsert(
            user_id=user_id,
            provider=provider,
            auth_token_in=OAuthProviderUserTokenCreateInputFactory.build(**params),
        )

    return auth_token


# --- Providers impl ---


@pytest.fixture
async def spotify_oauth(
    monkeypatch: pytest.MonkeyPatch,
    rate_limiter: RateLimiterPort,
) -> AsyncGenerator[SpotifyOAuthAdapter]:
    base_url: str | None = os.getenv("WIREMOCK_SPOTIFY_BASE_URL")

    monkeypatch.setattr(SpotifyOAuthAdapter._send.retry, "stop", stop_after_attempt(1))

    async with SpotifyOAuthAdapter(
        client_id="dummy-client-id",
        client_secret="dummy-client-secret",
        rate_limiter=rate_limiter,
        # Never reached by a test's calls, unless the test sets its own
        rate_limit=RateLimit(hits=1000, period=timedelta(seconds=30)),
        redirect_uri=HttpUrl("https://app.example.com/spotify/callback"),
        base_url=HttpUrl(base_url) if base_url else None,
        # For simplicity, we are using the same WireMock server for these two dedicated endpoints
        auth_endpoint=HttpUrl(f"{base_url}/authorize") if base_url else None,
        token_endpoint=HttpUrl(f"{base_url}/api/token") if base_url else None,
        # Don't verify the self-signed cert of WireMock
        verify_ssl=False,
        max_retry_wait=5,
    ) as client:
        yield client


@pytest.fixture
def spotify_session_client(
    user: User,
    auth_token: OAuthProviderUserToken,
    uow_session_factory: async_sessionmaker[AsyncSession],
    token_cipher: TokenCipherPort,
    spotify_oauth: SpotifyOAuthAdapter,
) -> SpotifyOAuthSessionClient:
    return SpotifyOAuthSessionClient(
        user=user,
        auth_token=auth_token,
        # Its own unit of work, as in production: a refresh happens in the middle of a remote call.
        uow=SQLUnitOfWork(uow_session_factory, token_cipher),
        oauth_client=spotify_oauth,
    )


@pytest.fixture
def spotify_library(
    user: User,
    spotify_session_client: SpotifyOAuthSessionClient,
) -> SpotifyLibraryAdapter:
    return SpotifyLibraryAdapter(
        user=user,
        session_client=spotify_session_client,
    )


@pytest.fixture
def spotify_catalog(spotify_oauth: SpotifyOAuthAdapter, spotify_app_token_stub: None) -> SpotifyCatalogAdapter:
    return SpotifyCatalogAdapter(spotify_oauth, app_token=SpotifyAppToken(buffer_seconds=300), timeout=5.0)


@pytest.fixture
def spotify_streaming_history() -> SpotifyStreamingHistoryAdapter:
    return SpotifyStreamingHistoryAdapter()


# --- Advisor impls ---


@pytest.fixture
async def openrouter_advisor(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[OpenRouterAdvisorAdapter]:
    monkeypatch.setattr(OpenRouterClient.make_api_call.retry, "stop", stop_after_attempt(1))

    async with OpenRouterAdvisorAdapter(
        client=OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl(os.environ["WIREMOCK_OPENROUTER_BASE_URL"]),
            verify_ssl=False,
        ),
        llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
    ) as advisor:
        yield advisor


@pytest.fixture
def progress_output() -> io.StringIO:
    return io.StringIO()


@pytest.fixture
def progress(progress_output: io.StringIO) -> RichProgressAdapter:
    """The CLI's progress display, writing its lines to `progress_output` (wide enough not to wrap)."""
    return RichProgressAdapter(console=Console(file=progress_output, width=200), animated=False)


@pytest.fixture
async def openrouter_enricher(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[OpenRouterTrackEnricherAdapter]:
    monkeypatch.setattr(OpenRouterClient.make_api_call.retry, "stop", stop_after_attempt(1))

    async with OpenRouterTrackEnricherAdapter(
        client=OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl(os.environ["WIREMOCK_OPENROUTER_BASE_URL"]),
            verify_ssl=False,
        ),
        llm=LLMSettings(MODEL="google/gemini-2.5-flash-lite", REASONING_EFFORT=ReasoningEffort.LOW),
    ) as enricher:
        yield enricher


@pytest.fixture
async def openrouter_profiler(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[OpenRouterTasteProfileAdapter]:
    monkeypatch.setattr(OpenRouterClient.make_api_call.retry, "stop", stop_after_attempt(1))

    async with OpenRouterTasteProfileAdapter(
        client=OpenRouterClient(
            api_key="dummy-api-key",
            base_url=HttpUrl(os.environ["WIREMOCK_OPENROUTER_BASE_URL"]),
            verify_ssl=False,
        ),
        segment_llm=LLMSettings(MODEL="google/gemini-2.5-flash-lite", REASONING_EFFORT=ReasoningEffort.LOW),
        merge_llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
        reflect_llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
    ) as profiler:
        yield profiler


# --- Wiremock ---


@pytest.fixture
def spotify_wiremock() -> Iterable[WireMockContext]:
    with WireMockContext(base_url=os.getenv("WIREMOCK_SPOTIFY_ADMIN_URL", "")) as wiremock_context:
        yield wiremock_context


@pytest.fixture
def spotify_app_token_stub(spotify_wiremock: WireMockContext) -> None:
    """The application's token, as the client credentials flow gives it: no refresh token."""
    spotify_wiremock.create_mapping(
        method="POST",
        url_path="/api/token",
        status=200,
        json_body={"token_type": "Bearer", "access_token": "dummy-app-token", "expires_in": 3600},
    )


@pytest.fixture
def openrouter_wiremock() -> Iterable[WireMockContext]:
    with WireMockContext(base_url=os.environ["WIREMOCK_OPENROUTER_ADMIN_URL"]) as wiremock_context:
        yield wiremock_context


@pytest.fixture
def google_token_path(monkeypatch: pytest.MonkeyPatch) -> str:
    """Google's token endpoint, on the Spotify WireMock: a path of the test's own."""
    path = f"/google/{uuid.uuid4()}/token"
    monkeypatch.setattr(
        google_settings, "TOKEN_ENDPOINT", HttpUrl(f"{os.environ['WIREMOCK_SPOTIFY_ADMIN_URL']}{path}")
    )
    return path


@pytest.fixture
def google_claims(request: pytest.FixtureRequest) -> dict[str, Any]:
    """What Google says of a user with a Gmail address."""
    return {
        "iss": "https://accounts.google.com",
        "aud": "dummy-google-client-id",
        "exp": datetime.now(UTC) + timedelta(hours=1),
        "sub": uuid.uuid4().hex,
        "email": f"{uuid.uuid4().hex}@gmail.com",
        "email_verified": True,
        "nonce": "dummy-nonce-of-the-browser",
    } | getattr(request, "param", {})


@pytest.fixture
def google_token_stub(
    google_token_path: str,
    google_claims: dict[str, Any],
    spotify_wiremock: WireMockContext,
) -> None:
    # Signed by any key: the signature is not checked
    id_token = jwt.encode(google_claims, "a-key-of-the-tests-that-signs-nothing-real")
    spotify_wiremock.create_mapping(
        method="POST",
        url_path=google_token_path,
        status=200,
        json_body={"access_token": "dummy-google-access-token", "expires_in": 3599, "id_token": id_token},
    )


@pytest.fixture
def push_sender() -> PushNotificationSenderPort:
    """Sends to the Spotify WireMock, whose stubs under `/push/` stand for a push service."""
    return WebPushNotificationSender(
        private_key=SecretStr("IvxiRA7VvgSuA-T35zmogO11s4t5X2qdLjzUnWfuNgs"),
        public_key="BKJ6Nej50-Yn19z_K7QaSk47m-9mx09knjFLELYBSReTY6J_q5mUcHy8SJt7AZdlqJK9VWhqq7cnLQ7nl9S7AXs",
        subject="mailto:admin@example.com",
        allowed_origins=[os.environ["WIREMOCK_SPOTIFY_ADMIN_URL"]],
        timeout=5.0,
    )


@pytest.fixture
def openrouter_settings_wiremock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Points the OpenRouter client built by the wiring at WireMock, which serves a self-signed certificate."""
    monkeypatch.setattr(openrouter_settings, "BASE_URL", HttpUrl(os.environ["WIREMOCK_OPENROUTER_BASE_URL"]))
    monkeypatch.setattr(openrouter_settings, "VERIFY_SSL", False)
    monkeypatch.setattr(OpenRouterClient.make_api_call.retry, "stop", stop_after_attempt(1))


@pytest.fixture
def spotify_settings_wiremock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Points the Spotify client built by the wiring at WireMock, which serves a self-signed certificate."""
    base_url = os.environ["WIREMOCK_SPOTIFY_BASE_URL"]
    monkeypatch.setattr(spotify_settings, "BASE_URL", HttpUrl(base_url))
    monkeypatch.setattr(spotify_settings, "TOKEN_ENDPOINT", HttpUrl(f"{base_url}/api/token"))
    monkeypatch.setattr(spotify_settings, "VERIFY_SSL", False)
    monkeypatch.setattr(SpotifyOAuthAdapter._send.retry, "stop", stop_after_attempt(1))


# --- Security impl helper ---


def get_access_token_manager() -> AccessTokenManagerPort:
    return JwtAccessTokenManager(key=app_settings.JWT_SIGNING_KEY)


def get_state_token_generator() -> StateTokenGeneratorPort:
    return SystemStateTokenGenerator()


def get_token_cipher() -> TokenCipherPort:
    return AesSivTokenCipher(key=app_settings.PROVIDER_TOKEN_ENCRYPTION_KEY)
