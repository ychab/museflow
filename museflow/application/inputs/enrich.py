from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta

from museflow.domain.enums import EnrichField
from museflow.domain.types import LLMBudgetAmounts


@dataclass(frozen=True, kw_only=True)
class EnrichTracksConfigInput:
    fields: frozenset[EnrichField] = frozenset(EnrichField)
    # Only these tracks; the user's whole library when None
    fingerprints: list[str] | None = None
    force: bool = False
    batch_size: int = 200
    limit: int | None = None
    # Each failed batch may still be billed (e.g. truncated replies): stop after this many failures in a row
    max_consecutive_failures: int = 3
    # Checked before each batch, under the user's own budgets; None: uncapped, the spend still counts
    default_budgets: LLMBudgetAmounts | None = None
    # No batch starts past it
    deadline: datetime | None = None
    # How long a batch holds its tracks: far longer than a batch, and as long a wait for a track left without an answer
    retry_after: timedelta = timedelta(days=1)
