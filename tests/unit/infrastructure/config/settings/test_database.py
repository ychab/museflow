from pydantic import ValidationError

import pytest

from museflow.infrastructure.config.settings.database import DatabaseSettings


class TestDatabaseSettings:
    def test__uri_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DATABASE_HOST", raising=False)
        monkeypatch.delenv("DATABASE_PORT", raising=False)
        monkeypatch.delenv("DATABASE_USER", raising=False)
        monkeypatch.delenv("DATABASE_PASSWORD", raising=False)
        monkeypatch.delenv("DATABASE_PATH", raising=False)

        monkeypatch.setenv("DATABASE_URI", "postgresql+asyncpg://user:pass@localhost:5432/testdb")
        settings = DatabaseSettings(_env_file=None)
        assert settings.URI is not None
        assert str(settings.URI.get_secret_value()) == "postgresql+asyncpg://user:pass@localhost:5432/testdb"

    def test__components_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DATABASE_URI", raising=False)

        monkeypatch.setenv("DATABASE_HOST", "localhost")
        monkeypatch.setenv("DATABASE_PORT", "5432")
        monkeypatch.setenv("DATABASE_USER", "testuser")
        monkeypatch.setenv("DATABASE_PASSWORD", "testpass")
        monkeypatch.setenv("DATABASE_PATH", "testdb")

        settings = DatabaseSettings(_env_file=None)
        assert settings.URI is not None
        assert str(settings.URI.get_secret_value()) == "postgresql+asyncpg://testuser:testpass@localhost:5432/testdb"

    def test__uri_takes_precedence(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DATABASE_URI", "postgresql+asyncpg://uri_user:pass@uri-host:5432/uri_db")
        monkeypatch.setenv("DATABASE_HOST", "component_host")
        monkeypatch.setenv("DATABASE_USER", "component_user")

        settings = DatabaseSettings(_env_file=None)
        assert settings.URI is not None
        assert str(settings.URI.get_secret_value()) == "postgresql+asyncpg://uri_user:pass@uri-host:5432/uri_db"

    def test__uri__wrong_scheme_raises_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DATABASE_URI", "mysql://user:leaky-password@localhost:3306/testdb")

        with pytest.raises(ValidationError, match="URL scheme should be") as exc_info:
            DatabaseSettings(_env_file=None)

        assert "leaky-password" not in str(exc_info.value)

    def test__uri__repr_hides_password(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DATABASE_URI", "postgresql+asyncpg://user:leaky-password@localhost:5432/testdb")

        settings = DatabaseSettings(_env_file=None)
        assert "leaky-password" not in repr(settings)

    def test__components__repr_hides_password(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DATABASE_URI", raising=False)
        monkeypatch.setenv("DATABASE_HOST", "localhost")
        monkeypatch.setenv("DATABASE_PORT", "5432")
        monkeypatch.setenv("DATABASE_USER", "testuser")
        monkeypatch.setenv("DATABASE_PASSWORD", "leaky-password")
        monkeypatch.setenv("DATABASE_PATH", "testdb")

        settings = DatabaseSettings(_env_file=None)
        assert "leaky-password" not in repr(settings)

    def test__missing_components_raises_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DATABASE_URI", raising=False)
        monkeypatch.delenv("DATABASE_USER", raising=False)
        monkeypatch.delenv("DATABASE_PASSWORD", raising=False)
        monkeypatch.delenv("DATABASE_PATH", raising=False)

        monkeypatch.setenv("DATABASE_HOST", "localhost")
        monkeypatch.setenv("DATABASE_PORT", "5432")

        with pytest.raises(ValidationError) as exc_info:
            # Disable .env file loading for this test
            DatabaseSettings(_env_file=None)

        error_message = str(exc_info.value)
        assert "DATABASE_URI not provided." in error_message
        assert "USER" in error_message
        assert "PASSWORD" in error_message
        assert "PATH" in error_message

    def test__idle_in_transaction_timeout_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DATABASE_IDLE_IN_TRANSACTION_TIMEOUT", raising=False)
        monkeypatch.setenv("DATABASE_URI", "postgresql+asyncpg://user:pass@localhost:5432/testdb")

        settings = DatabaseSettings(_env_file=None)
        assert settings.IDLE_IN_TRANSACTION_TIMEOUT == 60

    def test__idle_in_transaction_timeout_negative_raises_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DATABASE_URI", "postgresql+asyncpg://user:pass@localhost:5432/testdb")
        monkeypatch.setenv("DATABASE_IDLE_IN_TRANSACTION_TIMEOUT", "-1")

        with pytest.raises(ValidationError, match="IDLE_IN_TRANSACTION_TIMEOUT"):
            DatabaseSettings(_env_file=None)
