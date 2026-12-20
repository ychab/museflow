import asyncio
import traceback
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Final

from pydantic import PostgresDsn
from pydantic import Secret

from alembic import command
from alembic.config import Config
from sqlalchemy import URL
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.ext.asyncio import create_async_engine

import pytest

from museflow.infrastructure.settings.database import database_settings

ROOT_DIR = Path(__file__).parents[3]

# Percent-encoded in the URI, which the ConfigParser of Alembic reads as an interpolation
ENCODED_PASSWORD: Final[str] = "migration@pass"

# A migration that the existing rows break. The email is built by the database: whole in the code, the traceback would
# show it with the line
FAILING_REVISION: Final[str] = """
from alembic import op

revision = "failing"
down_revision = None


def upgrade() -> None:
    op.execute("CREATE TABLE account AS SELECT 'taken' || '@example.com' AS email FROM generate_series(1, 2)")
    op.create_index("uq_account_email", "account", ["email"], unique=True)
"""


class TestMigrations:
    # Read in the catalog rather than compared by Alembic, whose autogenerate misses server defaults, enum members and
    # the WHERE of a partial index
    SCHEMA_QUERIES: Final[dict[str, str]] = {
        "columns": """
            SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                pg_get_expr(d.adbin, d.adrelid)
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND c.relname <> 'alembic_version'
                AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY 1, 2
        """,
        "constraints": """
            SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
            FROM pg_constraint
            WHERE connamespace = 'public'::regnamespace AND conrelid::regclass::text <> 'alembic_version'
            ORDER BY 1, 2
        """,
        "indexes": """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public' AND tablename <> 'alembic_version'
            ORDER BY 1
        """,
        "enums": """
            SELECT t.typname, array_agg(e.enumlabel ORDER BY e.enumsortorder)
            FROM pg_type t
            JOIN pg_enum e ON e.enumtypid = t.oid
            WHERE t.typnamespace = 'public'::regnamespace
            GROUP BY t.typname
            ORDER BY 1
        """,
    }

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

    async def test__upgrade_head__matches_models(self, migration_db_url: str, async_engine: AsyncEngine) -> None:
        """The schema initial.py builds is the one the models build, which the rest of the suite runs on."""
        config = Config()
        config.set_main_option("script_location", str(ROOT_DIR / "migrations"))
        config.set_main_option("sqlalchemy.url", migration_db_url)

        # env.py calls asyncio.run(), which cannot run inside the test event loop.
        await asyncio.to_thread(command.upgrade, config, "head")

        migration_engine = create_async_engine(url=migration_db_url)
        try:
            async with migration_engine.connect() as migration_conn, async_engine.connect() as models_conn:
                for kind, query in self.SCHEMA_QUERIES.items():
                    migration_rows = (await migration_conn.execute(text(query))).all()
                    models_rows = (await models_conn.execute(text(query))).all()
                    assert migration_rows == models_rows, f"The {kind} of initial.py differ from the models"
        finally:
            await migration_engine.dispose()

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

    async def test__upgrade_head__error_hides_values(self, migration_db_url: str, tmp_path: Path) -> None:
        (tmp_path / "failing.py").write_text(FAILING_REVISION)
        config = Config()
        config.set_main_option("script_location", str(ROOT_DIR / "migrations"))
        config.set_main_option("path_separator", "os")
        config.set_main_option("version_locations", str(tmp_path))
        config.set_main_option("sqlalchemy.url", migration_db_url)

        with pytest.raises(IntegrityError) as exc_info:
            await asyncio.to_thread(command.upgrade, config, "head")

        logged = "".join(traceback.format_exception(exc_info.value))
        assert 'could not create unique index "uq_account_email"' in logged
        assert "taken@example.com" not in logged
