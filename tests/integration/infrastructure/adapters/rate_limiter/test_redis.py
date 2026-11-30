import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest
from redis.asyncio import Redis

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.infrastructure.adapters.rate_limiter.redis import RedisRateLimiter
from museflow.infrastructure.entrypoints.wiring import Wiring


class TestRedisRateLimiter:
    @pytest.fixture
    def rate_limiter(self, wiring: Wiring) -> RateLimiterPort:
        return wiring.build_rate_limiter()

    @pytest.fixture
    async def unavailable_redis_client(self) -> AsyncGenerator[Redis]:
        # Nothing listens on port 1: the connection is refused at once
        client = Redis(host="127.0.0.1", port=1, socket_connect_timeout=1)
        yield client
        await client.aclose()

    async def test__hit__nominal(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=3, period=timedelta(minutes=1))

        before = datetime.now(UTC)
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        allowed_at = await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)
        after = datetime.now(UTC)

        # One interval after the burst: 20 s, give or take the time the hits took
        assert allowed_at is not None
        assert before + timedelta(seconds=20) - timedelta(seconds=1) <= allowed_at <= after + timedelta(seconds=20)

    async def test__hit__refused__consumes_nothing(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))
        await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        first_allowed_at = await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)
        second_allowed_at = await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        assert first_allowed_at is not None
        assert second_allowed_at == first_allowed_at

    async def test__hit__budget_comes_back(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(milliseconds=50))
        assert await rate_limiter.hit(RateLimitScope.REGISTER_IP, "203.0.113.7", limit) is None

        allowed_at = await rate_limiter.hit(RateLimitScope.REGISTER_IP, "203.0.113.7", limit)
        assert allowed_at is not None

        # A millisecond more: the date is rounded to the microsecond, Redis's clock may be a hair behind
        await asyncio.sleep((allowed_at - datetime.now(UTC)).total_seconds() + 0.001)
        assert await rate_limiter.hit(RateLimitScope.REGISTER_IP, "203.0.113.7", limit) is None

    async def test__peek__consumes_nothing(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        assert await rate_limiter.peek(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.peek(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.peek(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is not None

    async def test__hit__subjects_apart(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "john@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is not None

    async def test__hit__scopes_apart(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        assert await rate_limiter.hit(RateLimitScope.LOGIN_IP, "203.0.113.7", limit) is None
        assert await rate_limiter.hit(RateLimitScope.REGISTER_IP, "203.0.113.7", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_IP, "203.0.113.7", limit) is not None

    async def test__hit__key(
        self,
        rate_limiter: RateLimiterPort,
        redis_client: Redis,
        redis_key_prefix: str,
    ) -> None:
        limit = RateLimit(hits=10, period=timedelta(minutes=15))

        await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        keys = [key.decode() async for key in redis_client.scan_iter(match=f"{redis_key_prefix}:*")]
        assert len(keys) == 1
        assert keys[0].startswith(f"{redis_key_prefix}:rate_limit:login:email:")
        assert "jane@example.com" not in keys[0]
        # Expires once its queue is empty: one interval after a single hit
        assert 0 < await redis_client.pttl(keys[0]) <= 90_000

    async def test__hit__redis_unavailable(
        self,
        unavailable_redis_client: Redis,
        redis_key_prefix: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        rate_limiter = RedisRateLimiter(unavailable_redis_client, key_prefix=redis_key_prefix)
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        with pytest.raises(RateLimiterUnavailableError, match="cannot answer for the scope login:email"):
            await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        assert "The rate limiter cannot reach Redis for the scope login:email" in caplog.text
        assert caplog.records[-1].levelname == "WARNING"
        assert caplog.records[-1].exc_info is not None
