import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Final
from typing import cast

from pydantic import PostgresDsn
from pydantic import Secret

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import URL
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import pytest

from museflow.infrastructure.adapters.database.models.base import Base
from museflow.infrastructure.config.settings.database import database_settings

ROOT_DIR = Path(__file__).parents[3]

# Percent-encoded in the URI, which the ConfigParser of Alembic reads as an interpolation
ENCODED_PASSWORD: Final[str] = "migration@pass"


class TestMigrations:
    @pytest.fixture
    async def migration_db_url(self, admin_database_url: URL, test_db_name: str) -> AsyncGenerator[str]:
        db_name = f"{test_db_name}_migrations"
        admin_engine = create_async_engine(url=admin_database_url, isolation_level="AUTOCOMMIT")

        async with admin_engine.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
            await conn.execute(text(f"CREATE DATABASE {db_name}"))

        yield admin_database_url.set(database=db_name).render_as_string(hide_password=False)

        async with admin_engine.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))

        await admin_engine.dispose()

    @pytest.fixture
    async def settings_db_name(self, admin_database_url: URL, test_db_name: str) -> AsyncGenerator[str]:
        """A database owned by a role whose password is percent-encoded in the URI, which the settings point to."""
        db_name = f"{test_db_name}_migrations_settings"
        role_name = db_name
        admin_engine = create_async_engine(url=admin_database_url, isolation_level="AUTOCOMMIT")

        async with admin_engine.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
            await conn.execute(text(f"DROP ROLE IF EXISTS {role_name}"))
            await conn.execute(text(f"CREATE ROLE {role_name} LOGIN PASSWORD '{ENCODED_PASSWORD}'"))
            await conn.execute(text(f"CREATE DATABASE {db_name} OWNER {role_name}"))

        yield db_name

        async with admin_engine.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
            await conn.execute(text(f"DROP ROLE IF EXISTS {role_name}"))

        await admin_engine.dispose()

    async def test__upgrade_head__matches_models(self, migration_db_url: str) -> None:
        config = Config()
        config.set_main_option("script_location", str(ROOT_DIR / "migrations"))
        config.set_main_option("sqlalchemy.url", migration_db_url)

        # env.py calls asyncio.run(), which cannot run inside the test event loop.
        await asyncio.to_thread(command.upgrade, config, "head")

        def diff(connection: Connection) -> list[object]:
            return cast(list[object], compare_metadata(MigrationContext.configure(connection), Base.metadata))

        engine = create_async_engine(url=migration_db_url)
        try:
            async with engine.connect() as conn:
                assert await conn.run_sync(diff) == []
        finally:
            await engine.dispose()

    async def test__upgrade_head__settings_uri_with_encoded_password(
        self,
        monkeypatch: pytest.MonkeyPatch,
        admin_database_url: URL,
        settings_db_name: str,
    ) -> None:
        uri = PostgresDsn.build(
            scheme="postgresql+asyncpg",
            host=admin_database_url.host or "",
            port=admin_database_url.port,
            username=settings_db_name,
            password=ENCODED_PASSWORD,
            path=settings_db_name,
        )
        monkeypatch.setattr(database_settings, "URI", Secret(uri))
        config = Config()
        config.set_main_option("script_location", str(ROOT_DIR / "migrations"))

        await asyncio.to_thread(command.upgrade, config, "head")

        engine = create_async_engine(url=admin_database_url.set(database=settings_db_name))
        try:
            async with engine.connect() as conn:
                assert await conn.scalar(text("SELECT count(*) FROM alembic_version")) == 1
        finally:
            await engine.dispose()
