import uuid
from abc import ABC
from abc import abstractmethod
from datetime import date
from datetime import datetime
from decimal import Decimal

from museflow.application.outputs.llm import LLMUsageSummary
from museflow.domain.entities.llm import LLMBudget
from museflow.domain.entities.llm import LLMUsageRecord
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import LLMUsageGroupBy


class LLMUsageRepository(ABC):
    """The history of what the LLM calls cost."""

    @abstractmethod
    async def get_list(self, user_id: uuid.UUID | None) -> list[LLMUsageRecord]:
        """Every usage row of the user, or of the service when None, oldest first."""
        ...

    @abstractmethod
    async def bulk_create(self, records: list[LLMUsageRecord]) -> int:
        """Saves the usage rows, skipping each one whose user, run, step and model already have a row.

        Returns:
            The number of rows created.
        """
        ...

    @abstractmethod
    async def bulk_accumulate(self, records: list[LLMUsageRecord]) -> None:
        """Adds the usage rows to those of their run: a row whose user, run, step and model already exist sums both.

        A link to a profile or a playlist given by a row is kept; one missing is left as it was.
        """
        ...

    @abstractmethod
    async def link_playlist(self, user_id: uuid.UUID, run_id: uuid.UUID, playlist_id: uuid.UUID) -> None:
        """Links every usage row of the run to the playlist it created, saved before the playlist existed."""
        ...

    @abstractmethod
    async def get_run_id(self, user_id: uuid.UUID, playlist_id: uuid.UUID) -> uuid.UUID | None:
        """The run that created the playlist, or None when no usage was saved for it."""
        ...

    @abstractmethod
    async def sum_cost(self, user_id: uuid.UUID | None, since: datetime) -> Decimal:
        """What the runs of the user, or of the service when None, cost from `since` on, by the date of their rows; 0
        without any."""
        ...

    @abstractmethod
    async def summarize(
        self,
        user_id: uuid.UUID | None,
        group_by: list[LLMUsageGroupBy],
        operation: LLMOperation | None = None,
        since: date | None = None,
        until: date | None = None,
    ) -> LLMUsageSummary:
        """Sums the LLM usage per group, with the grand total.

        The groups are sorted level by level, in the `group_by` order: months and runs chronologically, the other
        groupings by decreasing cost of the level (e.g. the priciest model first, then its efforts, priciest first).

        Args:
            user_id: The user whose usage is summed, or None for all of it: every user and the service.
            group_by: The groupings of the rows, one value per grouping in each group.
            operation: Only the runs of this operation, when given.
            since: Only the runs from this day on (UTC), when given.
            until: Only the runs up to this day included (UTC), when given.
        """
        ...


class LLMBudgetRepository(ABC):
    """The LLM budgets a user has in place of the defaults, one per period at most."""

    @abstractmethod
    async def get_list(self, user_id: uuid.UUID) -> list[LLMBudget]: ...

    @abstractmethod
    async def upsert(self, budget: LLMBudget) -> LLMBudget:
        """Saves the budget, replacing the amount of the user's budget for the same period if there is one."""
        ...

    @abstractmethod
    async def delete(self, user_id: uuid.UUID, period: LLMBudgetPeriod) -> bool:
        """Deletes the user's budget for the period, which then takes the default. Returns whether one existed."""
        ...
