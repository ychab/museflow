from collections.abc import AsyncGenerator
from collections.abc import Iterator
from concurrent.futures import Executor
from unittest import mock

from httpx import ASGITransport
from httpx import AsyncClient

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine

import pytest
from redis.asyncio import Redis

from museflow.application.ports.security import AccessTokenManagerPort
from museflow.domain.entities.user import UserSession
from museflow.infrastructure.entrypoints.api.dependencies import get_access_token_manager
from museflow.infrastructure.entrypoints.api.dependencies import get_password_hasher
from museflow.infrastructure.entrypoints.api.dependencies import get_provider_oauth
from museflow.infrastructure.entrypoints.api.main import app
from museflow.infrastructure.entrypoints.wiring import Wiring


@pytest.fixture(name="mock_api_logger")
def block_api_logging_reconfiguration() -> Iterator[mock.Mock]:
    """Prevents FastAPI lifespan from overwriting test logging config."""
    with mock.patch("museflow.infrastructure.entrypoints.api.main.configure_loggers") as patched:
        yield patched


@pytest.fixture
async def unavailable_session_factory(
    admin_database_url: URL,
    test_db_name: str,
) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """Sessions on a database that doesn't exist: their first query fails with PostgreSQL's real error."""
    engine = create_async_engine(admin_database_url.set(database=f"{test_db_name}_missing"))
    yield async_sessionmaker(engine)
    await engine.dispose()


@pytest.fixture
def access_token(access_token_manager: AccessTokenManagerPort, user_session: UserSession) -> str:
    return access_token_manager.create(user_id=user_session.user_id, session_id=user_session.id)


@pytest.fixture
async def async_client(
    mock_api_logger: None,
    uow_session_factory: async_sessionmaker[AsyncSession],
    redis_client: Redis,
    password_hashing_executor: Executor,
    request: pytest.FixtureRequest,
) -> AsyncGenerator[AsyncClient]:
    """
    AsyncClient with optional authentication.

    IMPORTANT: Place fixtures dependencies first:
        async def test_XXX(user, access_token, spotify_client, async_client):
    NOT: async_client BEFORE:
        async def test_XXX(async_client, user, access_token, spotify_client):

    Usage:
        # Anonymous
        async def test__public(async_client): ...

        # Authenticated (note the order!)
        async def test__protected(access_token, async_client): ...

        # Authenticated with spotify_mock (note the order!)
        async def test__protected(access_token, spotify_client, async_client): ...

        etc.
    """

    # Units of work run on the test connection, each block in a savepoint of the test transaction, unless the test
    # asks for the unavailable database
    if "unavailable_session_factory" in request.fixturenames:
        session_factory = request.getfixturevalue("unavailable_session_factory")
    else:
        session_factory = uow_session_factory

    # The rate limits count in the Redis of the test process, unless the test asks for the unavailable one
    if "unavailable_redis_client" in request.fixturenames:
        redis = request.getfixturevalue("unavailable_redis_client")
    else:
        redis = redis_client

    # The files go to the test's directory, unless the test asks for the unavailable bucket
    s3_store = None
    if "unavailable_s3_store" in request.fixturenames:
        s3_store = request.getfixturevalue("unavailable_s3_store")

    wiring = Wiring(session_factory, redis, password_hashing_executor, s3_store)
    # In the state the lifespan would fill, as the routes that check the token first read it there
    app.state.wiring = wiring

    # Override Spotify client if fixture is used
    if "spotify_oauth" in request.fixturenames:
        spotify_client_fixture = request.getfixturevalue("spotify_oauth")
        app.dependency_overrides[get_provider_oauth] = lambda: spotify_client_fixture

    # Override security password hasher ports
    if "password_hasher" in request.fixturenames:
        password_hasher_fixture = request.getfixturevalue("password_hasher")
        app.dependency_overrides[get_password_hasher] = lambda: password_hasher_fixture

    # Override security access token manager ports
    if "access_token_manager" in request.fixturenames:
        access_token_manager_fixture = request.getfixturevalue("access_token_manager")
        app.dependency_overrides[get_access_token_manager] = lambda: access_token_manager_fixture

    # Check if access_token fixture is available in test
    headers: dict[str, str] = {}
    if "access_token" in request.fixturenames:
        access_token = request.getfixturevalue("access_token")
        headers["Authorization"] = f"Bearer {access_token}"

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers=headers,
    ) as client:
        yield client

    # Clean up
    app.dependency_overrides.clear()
    del app.state.wiring
