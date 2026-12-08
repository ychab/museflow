from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True, kw_only=True)
class RateLimit:
    """At most `hits` in a row, given back one at a time over `period`: one every `interval`."""

    hits: int
    period: timedelta

    def __post_init__(self) -> None:
        if self.hits < 1:
            raise ValueError(f"A rate limit allows at least one hit, got {self.hits}")
        if self.period <= timedelta(0):
            raise ValueError(f"A rate limit has a positive period, got {self.period}")

    @property
    def interval(self) -> timedelta:
        return self.period / self.hits


@dataclass(frozen=True, kw_only=True)
class RateLimitSlot:
    """A slot asked of a rate limit: how long until it starts, and whether it was taken."""

    wait: timedelta
    # False: the slot starts after the longest wait the caller accepts, so nothing was taken
    reserved: bool
