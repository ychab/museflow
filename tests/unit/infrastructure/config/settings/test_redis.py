from pydantic import ValidationError

import pytest

from museflow.infrastructure.config.settings.redis import RedisSettings


class TestRedisSettings:
    def test__url_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for component in ("HOST", "PORT", "PASSWORD", "DB"):
            monkeypatch.delenv(f"REDIS_{component}", raising=False)
        monkeypatch.setenv("REDIS_URL", "redis://:pass@redis:6379/0")

        settings = RedisSettings(_env_file=None)
        assert settings.URL is not None
        assert str(settings.URL.get_secret_value()) == "redis://:pass@redis:6379/0"

    def test__components_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("REDIS_URL", raising=False)
        monkeypatch.delenv("REDIS_PASSWORD", raising=False)
        monkeypatch.delenv("REDIS_DB", raising=False)
        monkeypatch.setenv("REDIS_HOST", "localhost")
        monkeypatch.setenv("REDIS_PORT", "6380")

        settings = RedisSettings(_env_file=None)
        assert settings.URL is not None
        assert str(settings.URL.get_secret_value()) == "redis://localhost:6380/0"

    def test__components_only__password_and_db(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("REDIS_URL", raising=False)
        monkeypatch.setenv("REDIS_HOST", "localhost")
        monkeypatch.setenv("REDIS_PORT", "6379")
        monkeypatch.setenv("REDIS_PASSWORD", "test@pass")
        monkeypatch.setenv("REDIS_DB", "2")

        settings = RedisSettings(_env_file=None)
        assert settings.URL is not None
        assert str(settings.URL.get_secret_value()) == "redis://:test%40pass@localhost:6379/2"

    def test__url_takes_precedence(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("REDIS_URL", "redis://url-host:6379/0")
        monkeypatch.setenv("REDIS_HOST", "component_host")

        settings = RedisSettings(_env_file=None)
        assert settings.URL is not None
        assert str(settings.URL.get_secret_value()) == "redis://url-host:6379/0"

    def test__missing_components_raises_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("REDIS_URL", raising=False)
        monkeypatch.delenv("REDIS_PORT", raising=False)
        monkeypatch.setenv("REDIS_HOST", "localhost")

        with pytest.raises(ValidationError, match="REDIS_URL not provided.*PORT"):
            RedisSettings(_env_file=None)

    def test__missing_components__password_not_in_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for component in ("URL", "HOST", "PORT"):
            monkeypatch.delenv(f"REDIS_{component}", raising=False)
        monkeypatch.setenv("REDIS_PASSWORD", "leaky-password")

        with pytest.raises(ValidationError, match="REDIS_URL not provided") as exc_info:
            RedisSettings(_env_file=None)

        assert "leaky-password" not in str(exc_info.value)

    def test__url__wrong_scheme_raises_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("REDIS_URL", "amqp://user:leaky-password@rabbitmq:5672//")

        with pytest.raises(ValidationError, match="URL scheme should be") as exc_info:
            RedisSettings(_env_file=None)

        assert "leaky-password" not in str(exc_info.value)

    def test__url__repr_hides_password(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("REDIS_URL", "redis://:leaky-password@redis:6379/0")

        settings = RedisSettings(_env_file=None)
        assert "leaky-password" not in repr(settings)

    def test__components__repr_hides_password(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("REDIS_URL", raising=False)
        monkeypatch.setenv("REDIS_HOST", "localhost")
        monkeypatch.setenv("REDIS_PORT", "6379")
        monkeypatch.setenv("REDIS_PASSWORD", "leaky-password")

        settings = RedisSettings(_env_file=None)
        assert "leaky-password" not in repr(settings)
