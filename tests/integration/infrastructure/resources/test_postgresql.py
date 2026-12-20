import asyncio
import traceback
import uuid
from collections.abc import AsyncGenerator

from sqlalchemy import URL
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.ext.asyncio import async_sessionmaker

import pytest

from museflow.application.ports.security import TokenCipherPort
from museflow.domain.exceptions import UserAlreadyExistsError
from museflow.infrastructure.adapters.database.unit_of_work import SQLUnitOfWork
from museflow.infrastructure.resources.postgresql import create_engine
from museflow.infrastructure.settings.database import database_settings

from tests.unit.factories.inputs.user import UserCreateInputFactory


class TestCreateEngine:
    @pytest.fixture
    async def engine(
        self,
        request: pytest.FixtureRequest,
        admin_database_url: URL,
        test_db_name: str,
    ) -> AsyncGenerator[AsyncEngine]:
        url = admin_database_url.set(database=test_db_name)
        engine = create_engine(
            url.render_as_string(hide_password=False),
            **{
                "idle_in_transaction_timeout": database_settings.IDLE_IN_TRANSACTION_TIMEOUT,
                "pool_size": database_settings.POOL_SIZE,
                "max_overflow": database_settings.MAX_OVERFLOW,
                "show_values_in_errors": database_settings.SHOW_VALUES_IN_ERRORS,
            }
            | request.param,
        )
        yield engine
        await engine.dispose()

    @pytest.mark.parametrize("engine", [{"idle_in_transaction_timeout": 60}], indirect=True)
    async def test__idle_in_transaction_timeout__reaches_postgresql(self, engine: AsyncEngine) -> None:
        async with engine.connect() as conn:
            assert await conn.scalar(text("SHOW idle_in_transaction_session_timeout")) == "1min"

    @pytest.mark.parametrize("engine", [{"idle_in_transaction_timeout": 1}], indirect=True)
    async def test__block_left_idle__fails_loudly(self, engine: AsyncEngine, token_cipher: TokenCipherPort) -> None:
        unit_of_work = SQLUnitOfWork(async_sessionmaker(bind=engine, expire_on_commit=False), token_cipher)

        with pytest.raises(DBAPIError, match="connection is closed"):
            async with unit_of_work as uow:
                await uow.tracks.get_list(user_id=uuid.uuid4())
                await asyncio.sleep(1.5)  # A remote call inside the block, by mistake
                await uow.tracks.get_list(user_id=uuid.uuid4())

    @pytest.mark.parametrize(
        ("engine", "shown"),
        [({"show_values_in_errors": False}, False), ({"show_values_in_errors": True}, True)],
        indirect=["engine"],
    )
    async def test__show_values_in_errors__unique_violation(
        self,
        engine: AsyncEngine,
        shown: bool,
        token_cipher: TokenCipherPort,
    ) -> None:
        unit_of_work = SQLUnitOfWork(async_sessionmaker(bind=engine, expire_on_commit=False), token_cipher)
        user_in = UserCreateInputFactory.build(email="taken@example.com")

        with pytest.raises(UserAlreadyExistsError) as exc_info:
            async with unit_of_work as uow:
                await uow.users.create(user_in, hashed_password="first-hash")
                await uow.users.create(user_in, hashed_password="second-hash")

        # As a log prints it, the errors it comes from included
        logged = "".join(traceback.format_exception(exc_info.value))
        assert 'unique constraint "ix_museflow_user_email"' in logged
        assert ("Key (email)=(taken@example.com)" in logged) is shown
        assert ("[parameters: (" in logged) is shown
