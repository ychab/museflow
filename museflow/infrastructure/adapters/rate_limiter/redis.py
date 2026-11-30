import hashlib
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final

from redis.asyncio import Redis
from redis.exceptions import RedisError

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.infrastructure.config.settings.redis import redis_settings

# GCRA (generic cell rate algorithm). The key holds one date, in microseconds: when its queue of hits will be empty
# (the theoretical arrival time). A hit adds one interval to it, and is allowed while the new date stays within
# now + period. Returns -1 when allowed, otherwise the date from which the hit will be.
# The clock is Redis's own (TIME), shared by every process whatever their clocks say; Redis runs one script at a
# time, so two hits never read the same date. The date is written with '%.0f': Lua turns a number into a string with
# 14 significant digits, and a date in microseconds has 16.
_GCRA_SCRIPT: Final[str] = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local interval = tonumber(ARGV[1])
local period = tonumber(ARGV[2])

local tat = math.max(tonumber(redis.call('GET', KEYS[1]) or now), now)
local new_tat = tat + interval
local allowed_at = new_tat - period
if allowed_at > now then
    return allowed_at
end

if ARGV[3] == '1' then
    redis.call('SET', KEYS[1], string.format('%.0f', new_tat), 'PX', math.ceil((new_tat - now) / 1000))
end
return -1
"""


def create_redis_client_from_settings() -> Redis:
    """Builds the Redis client of a process: it connects on its first command, and is closed (`aclose`) on shutdown.

    Raises:
        RuntimeError: If the Redis settings are missing.
    """
    if redis_settings.URL is None:
        raise RuntimeError("Did you forget to export REDIS_ env vars?")

    return Redis.from_url(
        redis_settings.URL.get_secret_value(),
        socket_timeout=redis_settings.SOCKET_TIMEOUT_SECONDS,
        socket_connect_timeout=redis_settings.SOCKET_TIMEOUT_SECONDS,
    )


class RedisRateLimiter(RateLimiterPort):
    """The rate limits in Redis, shared by every process connected to it.

    A key is `<prefix>:<scope>:<sha256 of the subject>`: Redis never holds an email or an address in clear. It expires
    once its queue is empty, so nothing needs purging.
    """

    def __init__(self, client: Redis, key_prefix: str) -> None:
        self._script = client.register_script(_GCRA_SCRIPT)
        self._key_prefix = key_prefix

    async def peek(self, scope: str, subject: str, limit: RateLimit) -> datetime | None:
        return await self._run(scope, subject, limit, consume=False)

    async def hit(self, scope: str, subject: str, limit: RateLimit) -> datetime | None:
        return await self._run(scope, subject, limit, consume=True)

    async def _run(self, scope: str, subject: str, limit: RateLimit, consume: bool) -> datetime | None:
        key = f"{self._key_prefix}:{scope}:{hashlib.sha256(subject.encode()).hexdigest()}"
        args = [self._to_microseconds(limit.interval), self._to_microseconds(limit.period), int(consume)]

        try:
            allowed_at = await self._script(keys=[key], args=args)
        except RedisError as e:
            raise RateLimiterUnavailableError(f"The rate limiter cannot answer for the scope {scope}") from e

        if allowed_at < 0:
            return None
        return datetime.fromtimestamp(allowed_at / 1_000_000, tz=UTC)

    @staticmethod
    def _to_microseconds(duration: timedelta) -> int:
        # At least one: an interval of zero would allow every hit
        return max(1, duration // timedelta(microseconds=1))
