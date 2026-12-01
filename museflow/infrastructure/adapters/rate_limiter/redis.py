import hashlib
import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final

from redis.asyncio import Redis
from redis.commands.core import AsyncScript
from redis.exceptions import RedisError

from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.value_objects.rate_limit import RateLimit

logger = logging.getLogger(__name__)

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

# Gives one hit back: the date moves one interval earlier, never before now. An empty queue is deleted, as it would
# have expired.
_REFUND_SCRIPT: Final[str] = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local interval = tonumber(ARGV[1])

local tat = tonumber(redis.call('GET', KEYS[1]))
if not tat then
    return 0
end

local new_tat = tat - interval
if new_tat <= now then
    redis.call('DEL', KEYS[1])
else
    redis.call('SET', KEYS[1], string.format('%.0f', new_tat), 'PX', math.ceil((new_tat - now) / 1000))
end
return 0
"""

# Fills the queue up to the brim until the delay is over: the date is set so that the next hit is allowed at
# now + delay, then one per interval. Never moves the date earlier: a longer wait asked before is kept.
_POSTPONE_SCRIPT: Final[str] = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local interval = tonumber(ARGV[1])
local period = tonumber(ARGV[2])
local delay = tonumber(ARGV[3])

local tat = math.max(tonumber(redis.call('GET', KEYS[1]) or now), now)
local new_tat = now + delay + period - interval
if new_tat > tat then
    redis.call('SET', KEYS[1], string.format('%.0f', new_tat), 'PX', math.ceil((new_tat - now) / 1000))
end
return 0
"""


class RedisRateLimiter(RateLimiterPort):
    """The rate limits in Redis, shared by every process connected to it.

    A key is `<prefix>:<scope>:<sha256 of the subject>`: Redis never holds an email or an address in clear. It expires
    once its queue is empty, so nothing needs purging.
    """

    def __init__(self, client: Redis, key_prefix: str) -> None:
        self._script = client.register_script(_GCRA_SCRIPT)
        self._refund_script = client.register_script(_REFUND_SCRIPT)
        self._postpone_script = client.register_script(_POSTPONE_SCRIPT)
        self._key_prefix = key_prefix

    async def peek(self, scope: RateLimitScope, subject: str, limit: RateLimit) -> datetime | None:
        return await self._take(scope, subject, limit, consume=False)

    async def hit(self, scope: RateLimitScope, subject: str, limit: RateLimit) -> datetime | None:
        return await self._take(scope, subject, limit, consume=True)

    async def refund(self, scope: RateLimitScope, subject: str, limit: RateLimit) -> None:
        await self._run(self._refund_script, scope, subject, args=[self._to_microseconds(limit.interval)])

    async def postpone(self, scope: RateLimitScope, subject: str, limit: RateLimit, delay: timedelta) -> None:
        args = [
            self._to_microseconds(limit.interval),
            self._to_microseconds(limit.period),
            self._to_microseconds(delay),
        ]
        await self._run(self._postpone_script, scope, subject, args)

    async def _take(self, scope: RateLimitScope, subject: str, limit: RateLimit, consume: bool) -> datetime | None:
        args = [self._to_microseconds(limit.interval), self._to_microseconds(limit.period), int(consume)]
        allowed_at = await self._run(self._script, scope, subject, args)

        if allowed_at < 0:
            return None
        return datetime.fromtimestamp(allowed_at / 1_000_000, tz=UTC)

    async def _run(self, script: AsyncScript, scope: RateLimitScope, subject: str, args: list[int]) -> int:
        key = f"{self._key_prefix}:{scope}:{hashlib.sha256(subject.encode()).hexdigest()}"

        try:
            result: int = await script(keys=[key], args=args)
        except RedisError as e:
            # The callers refuse or wait without a word: the cause of the outage is told here
            logger.warning(f"The rate limiter cannot reach Redis for the scope {scope}", exc_info=True)
            raise RateLimiterUnavailableError(f"The rate limiter cannot answer for the scope {scope}") from e

        return result

    @staticmethod
    def _to_microseconds(duration: timedelta) -> int:
        # At least one: an interval of zero would allow every hit
        return max(1, duration // timedelta(microseconds=1))
