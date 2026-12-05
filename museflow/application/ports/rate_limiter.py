from abc import ABC
from abc import abstractmethod
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta

from museflow.domain.enums import RateLimitScope
from museflow.domain.types import RateLimits
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.domain.value_objects.rate_limit import RateLimitSlot


class RateLimiterPort(ABC):
    """Rate limits shared by every process: the API and the workers count against the same state.

    A limit applies to a subject (an email, an IP address) within a scope (the login per email). A refusal raises
    nothing: the caller decides whether it refuses the request or waits until the date returned.
    """

    @abstractmethod
    async def hit(self, scope: RateLimitScope, subject: str, limit: RateLimit) -> datetime | None:
        """Consumes a hit if it is allowed now; a refused hit consumes nothing.

        Returns:
            None if it was allowed, otherwise the date from which it will be.

        Raises:
            RateLimiterUnavailableError: If the limiter cannot answer.
        """

    @abstractmethod
    async def hit_all(self, subjects: Mapping[RateLimitScope, str], limits: RateLimits) -> datetime | None:
        """Consumes a hit in the limit of every scope given, if they all allow it now, or none: a hit refused by one
        limit holds no room in the others, not even for a moment.

        Returns:
            None if they were allowed, otherwise the latest date from which a refused one will be.

        Raises:
            RateLimiterUnavailableError: If the limiter cannot answer.
        """

    @abstractmethod
    async def reserve(
        self,
        scope: RateLimitScope,
        subject: str,
        limit: RateLimit,
        max_wait: timedelta,
    ) -> RateLimitSlot:
        """Takes the next free slot, now or later, for a caller that waits for it: the slots are served in the order
        asked, one call each, instead of every waiter polling for the same one.

        Returns:
            The slot, taken unless it starts more than `max_wait` from now: then nothing is consumed.

        Raises:
            RateLimiterUnavailableError: If the limiter cannot answer.
        """

    @abstractmethod
    async def refund(self, scope: RateLimitScope, subject: str, limit: RateLimit) -> None:
        """Gives back one hit consumed earlier: a hit taken before an outcome was known, which turned out not to count.

        Raises:
            RateLimiterUnavailableError: If the limiter cannot answer.
        """

    @abstractmethod
    async def postpone(self, scope: RateLimitScope, subject: str, limit: RateLimit, delay: timedelta) -> None:
        """Refuses every hit for `delay`, then allows them again one interval at a time, without a burst: the wait
        a remote service asked for (a `Retry-After`), told to every process. A wait already longer is kept.

        Raises:
            RateLimiterUnavailableError: If the limiter cannot answer.
        """
