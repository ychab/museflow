import asyncio
from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest
from opentelemetry.sdk.metrics.export import NumberDataPoint
from redis.asyncio import Redis

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.infrastructure.adapters.rate_limiter.redis import RedisRateLimiter

from tests.conftest import MetricsCollector


class TestRedisRateLimiter:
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
        assert await rate_limiter.hit(RateLimitScope.EMAIL_IP, "203.0.113.7", limit) is None

        allowed_at = await rate_limiter.hit(RateLimitScope.EMAIL_IP, "203.0.113.7", limit)
        assert allowed_at is not None

        # A millisecond more: the date is rounded to the microsecond, Redis's clock may be a hair behind
        await asyncio.sleep((allowed_at - datetime.now(UTC)).total_seconds() + 0.001)
        assert await rate_limiter.hit(RateLimitScope.EMAIL_IP, "203.0.113.7", limit) is None

    async def test__reserve__slots_in_order(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=2, period=timedelta(minutes=1))
        max_wait = timedelta(minutes=1)

        slots = [
            await rate_limiter.reserve(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, max_wait) for _ in range(4)
        ]

        assert all(slot.reserved for slot in slots)
        # The burst of 2 starts at once, then one slot every interval (30 s), give or take the time the calls took
        assert slots[0].wait == slots[1].wait == timedelta(0)
        assert timedelta(seconds=29) <= slots[2].wait <= timedelta(seconds=30)
        assert timedelta(seconds=59) <= slots[3].wait <= timedelta(seconds=60)

    async def test__reserve__beyond_max_wait__takes_nothing(
        self,
        rate_limiter: RateLimiterPort,
        collect_metrics: MetricsCollector,
    ) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))
        await rate_limiter.reserve(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(minutes=1))

        refused = await rate_limiter.reserve(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(seconds=1))
        reserved = await rate_limiter.reserve(
            RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(minutes=2)
        )

        assert not refused.reserved
        # The refused slot was not taken: the next one gets the same, one interval after the first
        assert reserved.reserved
        assert timedelta(seconds=59) <= reserved.wait <= refused.wait <= timedelta(seconds=60)
        # The provider's client counts it, in `museflow.provider.rate_limited`
        assert "museflow.rate_limit.refused" not in collect_metrics()

    async def test__reserve__after_postpone(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=3, period=timedelta(minutes=1))

        await rate_limiter.postpone(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(minutes=10))
        slot = await rate_limiter.reserve(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(hours=1))

        assert slot.reserved
        assert timedelta(minutes=10) - timedelta(seconds=1) <= slot.wait <= timedelta(minutes=10)

    async def test__refund__gives_a_hit_back(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is not None

        await rate_limiter.refund(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None

    async def test__refund__last_hit__key_deleted(
        self,
        rate_limiter: RateLimiterPort,
        redis_client: Redis,
        redis_key_prefix: str,
    ) -> None:
        limit = RateLimit(hits=2, period=timedelta(minutes=1))
        await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        await rate_limiter.refund(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        assert [key async for key in redis_client.scan_iter(match=f"{redis_key_prefix}:*")] == []

    async def test__refund__no_key__nothing_written(
        self,
        rate_limiter: RateLimiterPort,
        redis_client: Redis,
        redis_key_prefix: str,
    ) -> None:
        limit = RateLimit(hits=2, period=timedelta(minutes=1))

        await rate_limiter.refund(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        assert [key async for key in redis_client.scan_iter(match=f"{redis_key_prefix}:*")] == []

    async def test__refund__keeps_the_other_hits(
        self,
        rate_limiter: RateLimiterPort,
        redis_client: Redis,
        redis_key_prefix: str,
    ) -> None:
        limit = RateLimit(hits=3, period=timedelta(minutes=1))
        await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)
        await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        await rate_limiter.refund(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        # One hit left in the queue: it empties one interval (20 s) from now
        keys = [key async for key in redis_client.scan_iter(match=f"{redis_key_prefix}:*")]
        assert 0 < await redis_client.pttl(keys[0]) <= 20_000

    async def test__hit__subjects_apart(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "john@example.com", limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit) is not None

    async def test__hit__scopes_apart(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        assert await rate_limiter.hit(RateLimitScope.LOGIN_IP, "203.0.113.7", limit) is None
        assert await rate_limiter.hit(RateLimitScope.EMAIL_IP, "203.0.113.7", limit) is None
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

    async def test__hit_all__nominal(self, rate_limiter: RateLimiterPort, collect_metrics: MetricsCollector) -> None:
        email_limit = RateLimit(hits=1, period=timedelta(minutes=1))
        ip_limit = RateLimit(hits=2, period=timedelta(minutes=1))
        subjects = {RateLimitScope.LOGIN_EMAIL: "jane@example.com", RateLimitScope.LOGIN_IP: "203.0.113.7"}
        limits = {RateLimitScope.LOGIN_EMAIL: email_limit, RateLimitScope.LOGIN_IP: ip_limit}

        assert await rate_limiter.hit_all(subjects, limits) is None
        assert "museflow.rate_limit.refused" not in collect_metrics()

        # Each limit took its hit: the email's only one, one of the address's two
        assert await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", email_limit) is not None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_IP, "203.0.113.7", ip_limit) is None
        assert await rate_limiter.hit(RateLimitScope.LOGIN_IP, "203.0.113.7", ip_limit) is not None

    async def test__hit_all__one_full__takes_nothing(
        self,
        rate_limiter: RateLimiterPort,
        collect_metrics: MetricsCollector,
    ) -> None:
        email_limit = RateLimit(hits=1, period=timedelta(minutes=1))
        ip_limit = RateLimit(hits=1, period=timedelta(minutes=1))
        subjects = {RateLimitScope.LOGIN_EMAIL: "jane@example.com", RateLimitScope.LOGIN_IP: "203.0.113.7"}
        limits = {RateLimitScope.LOGIN_EMAIL: email_limit, RateLimitScope.LOGIN_IP: ip_limit}
        before = datetime.now(UTC)
        await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", email_limit)

        allowed_at = await rate_limiter.hit_all(subjects, limits)
        after = datetime.now(UTC)

        # The email's date, one minute after its hit
        assert allowed_at is not None
        assert before + timedelta(minutes=1) - timedelta(seconds=1) <= allowed_at <= after + timedelta(minutes=1)
        [refused] = collect_metrics()["museflow.rate_limit.refused"]
        assert isinstance(refused, NumberDataPoint)
        assert refused.value == 1
        assert refused.attributes == {"museflow.rate_limit.scope": "login:email"}
        # The address had room: the refused attempt took none of it
        assert await rate_limiter.hit(RateLimitScope.LOGIN_IP, "203.0.113.7", ip_limit) is None

    async def test__hit_all__several_full__latest_date(
        self,
        rate_limiter: RateLimiterPort,
        collect_metrics: MetricsCollector,
    ) -> None:
        email_limit = RateLimit(hits=1, period=timedelta(minutes=1))
        ip_limit = RateLimit(hits=1, period=timedelta(minutes=10))
        subjects = {RateLimitScope.LOGIN_EMAIL: "jane@example.com", RateLimitScope.LOGIN_IP: "203.0.113.7"}
        limits = {RateLimitScope.LOGIN_EMAIL: email_limit, RateLimitScope.LOGIN_IP: ip_limit}
        await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", email_limit)
        await rate_limiter.hit(RateLimitScope.LOGIN_IP, "203.0.113.7", ip_limit)

        before = datetime.now(UTC)
        allowed_at = await rate_limiter.hit_all(subjects, limits)
        after = datetime.now(UTC)

        # The address's date, ten minutes away, not the email's one
        assert allowed_at is not None
        assert before + timedelta(minutes=10) - timedelta(seconds=1) <= allowed_at <= after + timedelta(minutes=10)
        # One refused attempt, counted by both limits
        email_refused, ip_refused = collect_metrics()["museflow.rate_limit.refused"]
        assert isinstance(email_refused, NumberDataPoint)
        assert email_refused.value == 1
        assert email_refused.attributes == {"museflow.rate_limit.scope": "login:email"}
        assert isinstance(ip_refused, NumberDataPoint)
        assert ip_refused.value == 1
        assert ip_refused.attributes == {"museflow.rate_limit.scope": "login:ip"}

    async def test__postpone__nominal(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=3, period=timedelta(minutes=1))

        before = datetime.now(UTC)
        await rate_limiter.postpone(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(milliseconds=50))
        allowed_at = await rate_limiter.hit(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit)
        after = datetime.now(UTC)

        assert allowed_at is not None
        assert before + timedelta(milliseconds=49) <= allowed_at <= after + timedelta(milliseconds=50)

        # Once the delay is over, one hit at a time again, without the burst of 3
        await asyncio.sleep((allowed_at - datetime.now(UTC)).total_seconds() + 0.001)
        assert await rate_limiter.hit(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit) is None
        assert await rate_limiter.hit(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit) is not None

    async def test__postpone__keeps_longer_wait(self, rate_limiter: RateLimiterPort) -> None:
        limit = RateLimit(hits=3, period=timedelta(minutes=1))

        before = datetime.now(UTC)
        await rate_limiter.postpone(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(minutes=10))
        await rate_limiter.postpone(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(seconds=1))
        allowed_at = await rate_limiter.hit(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit)

        assert allowed_at is not None
        assert allowed_at >= before + timedelta(minutes=10) - timedelta(seconds=1)

    async def test__hit__redis_unavailable(
        self,
        unavailable_redis_client: Redis,
        redis_key_prefix: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        rate_limiter = RedisRateLimiter(unavailable_redis_client, key_prefix=redis_key_prefix)
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        with pytest.raises(RateLimiterUnavailableError, match="cannot answer for login:email"):
            await rate_limiter.hit(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

        assert "The rate limiter cannot reach Redis for login:email" in caplog.text
        assert caplog.records[-1].levelname == "WARNING"
        assert caplog.records[-1].exc_info is not None

    async def test__refund__redis_unavailable(self, unavailable_redis_client: Redis, redis_key_prefix: str) -> None:
        rate_limiter = RedisRateLimiter(unavailable_redis_client, key_prefix=redis_key_prefix)
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        with pytest.raises(RateLimiterUnavailableError, match="cannot answer for login:email"):
            await rate_limiter.refund(RateLimitScope.LOGIN_EMAIL, "jane@example.com", limit)

    async def test__postpone__redis_unavailable(self, unavailable_redis_client: Redis, redis_key_prefix: str) -> None:
        rate_limiter = RedisRateLimiter(unavailable_redis_client, key_prefix=redis_key_prefix)
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        with pytest.raises(RateLimiterUnavailableError, match="cannot answer for provider:spotify"):
            await rate_limiter.postpone(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(seconds=1))

    async def test__reserve__redis_unavailable(self, unavailable_redis_client: Redis, redis_key_prefix: str) -> None:
        rate_limiter = RedisRateLimiter(unavailable_redis_client, key_prefix=redis_key_prefix)
        limit = RateLimit(hits=1, period=timedelta(minutes=1))

        with pytest.raises(RateLimiterUnavailableError, match="cannot answer for provider:spotify"):
            await rate_limiter.reserve(RateLimitScope.PROVIDER_SPOTIFY, "client-id", limit, timedelta(seconds=1))
