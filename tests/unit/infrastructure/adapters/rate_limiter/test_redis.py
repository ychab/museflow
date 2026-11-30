import pytest

from museflow.infrastructure.adapters.rate_limiter.redis import create_redis_client_from_settings
from museflow.infrastructure.config.settings.redis import redis_settings


class TestCreateRedisClientFromSettings:
    def test__missing_redis_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(redis_settings, "URL", None)

        with pytest.raises(RuntimeError, match="REDIS_ env vars"):
            create_redis_client_from_settings()
