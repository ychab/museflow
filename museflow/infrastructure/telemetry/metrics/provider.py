from datetime import timedelta
from enum import StrEnum
from typing import Final

from opentelemetry import metrics
from opentelemetry.metrics import Counter
from opentelemetry.metrics import Histogram
from opentelemetry.metrics import Meter

from museflow.domain.enums import MusicProvider


class RateLimitSource(StrEnum):
    HTTP_429 = "http_429"  # each 429 received, the retried ones included
    SHARED_LIMIT = "shared_limit"  # our own limit, when its next slot is too far to wait


class ProviderMetrics:
    _meter: Final[Meter] = metrics.get_meter("museflow")

    _NAME: Final[str] = "museflow.provider.name"
    _RATE_LIMIT_SOURCE: Final[str] = "museflow.rate_limit.source"

    _rate_limited: Final[Counter] = _meter.create_counter(
        "museflow.provider.rate_limited",
        unit="{refusal}",
        description="Provider calls refused by a rate limit, the provider's or the one our processes share",
    )
    _rate_limit_wait: Final[Histogram] = _meter.create_histogram(
        "museflow.provider.rate_limit_wait",
        unit="s",
        description="Wait of each provider call for its slot of the shared rate limit",
        # The first bucket holds the calls that don't wait
        explicit_bucket_boundaries_advisory=(0, 1, 5, 15, 30),
    )

    @classmethod
    def record_rate_limited(cls, provider: MusicProvider, source: RateLimitSource) -> None:
        cls._rate_limited.add(1, {cls._NAME: provider, cls._RATE_LIMIT_SOURCE: source})

    @classmethod
    def record_rate_limit_wait(cls, provider: MusicProvider, wait: timedelta) -> None:
        cls._rate_limit_wait.record(wait.total_seconds(), {cls._NAME: provider})
