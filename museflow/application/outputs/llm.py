from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from decimal import Decimal

from museflow.domain.enums import LLMBudgetPeriod


@dataclass(frozen=True, kw_only=True)
class LLMUsageTotals:
    """What a set of command runs spent on LLM calls."""

    runs: int = 0
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cost: Decimal = Decimal(0)
    duration: timedelta = timedelta(0)


@dataclass(frozen=True, kw_only=True)
class LLMUsageGroup:
    # One value per grouping, in the requested order. None when the runs have no value for a grouping: no profile
    # (enrich) or a deleted one, no user for what the service paid.
    values: list[str | None]
    totals: LLMUsageTotals


@dataclass(frozen=True, kw_only=True)
class LLMUsageSummary:
    """The LLM usage of a user, or of everyone and the service, per group, with the grand total (no subtotals).

    A run may span several groups (one per step or model), so the total counts its runs on its own.
    """

    groups: list[LLMUsageGroup]
    total: LLMUsageTotals


@dataclass(frozen=True, kw_only=True)
class LLMBudgetStatus:
    """Where a user, or the service, stands against the LLM budget of the current period."""

    period: LLMBudgetPeriod
    amount: Decimal
    is_default: bool  # the amount of the settings, with no budget of the user's own for the period
    spent: Decimal
    resets_at: datetime
