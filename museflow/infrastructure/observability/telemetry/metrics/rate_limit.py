from typing import Final

from opentelemetry import metrics
from opentelemetry.metrics import Counter
from opentelemetry.metrics import Meter

from museflow.domain.enums import RateLimitScope


class RateLimitMetrics:
    _meter: Final[Meter] = metrics.get_meter("museflow")

    _SCOPE: Final[str] = "museflow.rate_limit.scope"

    _refused: Final[Counter] = _meter.create_counter(
        "museflow.rate_limit.refused",
        unit="{refusal}",
        description="Hits refused by a rate limit of ours, the calls to the providers apart",
    )

    @classmethod
    def record_refused(cls, scope: RateLimitScope) -> None:
        """Call it for each limit that refuses: a login refused by two of them counts in both."""
        cls._refused.add(1, {cls._SCOPE: scope})
