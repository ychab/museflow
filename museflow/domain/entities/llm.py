import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from decimal import Decimal

from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import LLMOperation
from museflow.domain.value_objects.llm import LLMUsage


@dataclass(frozen=True, kw_only=True)
class LLMUsageRecord:
    """What one command run spent on one step and model."""

    id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID | None  # None: paid by the service, not by a user
    run_id: uuid.UUID
    operation: LLMOperation
    usage: LLMUsage

    # Null when the command had none (enrich, dry-run) or once the profile or playlist is deleted.
    profile_id: uuid.UUID | None = None
    playlist_id: uuid.UUID | None = None

    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, kw_only=True)
class LLMBudget:
    """The most a user may spend on LLM calls over a period, in USD, in place of the default of the settings."""

    id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID
    period: LLMBudgetPeriod
    amount: Decimal  # 0 forbids any paid job

    def __post_init__(self) -> None:
        if self.amount < 0:
            raise ValueError(f"An LLM budget cannot be negative: {self.amount}")
