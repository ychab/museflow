import hashlib
import logging
from collections.abc import Mapping
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any
from typing import Final

from redis.asyncio import Redis
from redis.commands.core import AsyncScript
from redis.exceptions import RedisError

from museflow import PROJECT_DIR
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.domain.value_objects.rate_limit import RateLimitSlot
from museflow.infrastructure.observability.telemetry.metrics.rate_limit import RateLimitMetrics

logger = logging.getLogger(__name__)

# Read once per process: the instances, built for every request and job, share them
_SCRIPTS_DIR: Final[Path] = PROJECT_DIR / "infrastructure" / "adapters" / "rate_limiter" / "scripts"
_GCRA_SCRIPT: Final[str] = (_SCRIPTS_DIR / "gcra.lua").read_text()
_RESERVE_SCRIPT: Final[str] = (_SCRIPTS_DIR / "reserve.lua").read_text()
_REFUND_SCRIPT: Final[str] = (_SCRIPTS_DIR / "refund.lua").read_text()
_POSTPONE_SCRIPT: Final[str] = (_SCRIPTS_DIR / "postpone.lua").read_text()


class RedisRateLimiter(RateLimiterPort):
    """The rate limits in Redis, shared by every process connected to it.

    A key is `<prefix>:<scope>:<sha256 of the subject>`: Redis never holds an email or an address in clear. It expires
    once its queue is empty, so nothing needs purging.
    """

    def __init__(self, client: Redis, key_prefix: str) -> None:
        self._script = client.register_script(_GCRA_SCRIPT)
        self._reserve_script = client.register_script(_RESERVE_SCRIPT)
        self._refund_script = client.register_script(_REFUND_SCRIPT)
        self._postpone_script = client.register_script(_POSTPONE_SCRIPT)
        self._key_prefix = key_prefix

    async def hit(self, scope: RateLimitScope, subject: str, limit: RateLimit) -> datetime | None:
        return await self.hit_all({scope: subject}, {scope: limit})

    async def hit_all(self, subjects: Mapping[RateLimitScope, str], limits: RateLimits) -> datetime | None:
        args = [
            microseconds
            for scope in subjects
            for microseconds in (
                self._to_microseconds(limits[scope].interval),
                self._to_microseconds(limits[scope].period),
            )
        ]
        allowed_dates = await self._run(self._script, subjects, args)

        refused = {scope: date for scope, date in zip(subjects, allowed_dates, strict=True) if date >= 0}
        if not refused:
            return None

        for scope in refused:
            RateLimitMetrics.record_refused(scope)

        return datetime.fromtimestamp(max(refused.values()) / 1_000_000, tz=UTC)

    async def reserve(
        self,
        scope: RateLimitScope,
        subject: str,
        limit: RateLimit,
        max_wait: timedelta,
    ) -> RateLimitSlot:
        args = [
            self._to_microseconds(limit.interval),
            self._to_microseconds(limit.period),
            self._to_microseconds(max_wait),
        ]
        reserved, wait = await self._run(self._reserve_script, {scope: subject}, args)

        return RateLimitSlot(wait=timedelta(microseconds=wait), reserved=bool(reserved))

    async def refund(self, scope: RateLimitScope, subject: str, limit: RateLimit) -> None:
        await self._run(self._refund_script, {scope: subject}, args=[self._to_microseconds(limit.interval)])

    async def postpone(self, scope: RateLimitScope, subject: str, limit: RateLimit, delay: timedelta) -> None:
        args = [
            self._to_microseconds(limit.interval),
            self._to_microseconds(limit.period),
            self._to_microseconds(delay),
        ]
        await self._run(self._postpone_script, {scope: subject}, args)

    async def _run(self, script: AsyncScript, subjects: Mapping[RateLimitScope, str], args: list[int]) -> Any:
        keys = [
            f"{self._key_prefix}:{scope}:{hashlib.sha256(subject.encode()).hexdigest()}"
            for scope, subject in subjects.items()
        ]

        try:
            # An integer, or a list of them for a script returning several values
            result = await script(keys=keys, args=args)
        except RedisError as e:
            scopes = ", ".join(subjects)
            # The callers refuse or wait without a word: the cause of the outage is told here
            logger.warning(f"The rate limiter cannot reach Redis for {scopes}", exc_info=True)
            raise RateLimiterUnavailableError(f"The rate limiter cannot answer for {scopes}") from e

        return result

    @staticmethod
    def _to_microseconds(duration: timedelta) -> int:
        # At least one: an interval of zero would allow every hit
        return max(1, duration // timedelta(microseconds=1))
