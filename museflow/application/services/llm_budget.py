import logging
import uuid
from datetime import datetime

from museflow.application.outputs.llm import LLMBudgetStatus
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.types import LLMBudgetAmounts
from museflow.domain.utils.llm import get_period_bounds

logger = logging.getLogger(__name__)


class LLMBudgetService:
    """Reads the LLM budgets of a user, or of the service, in the caller's open block."""

    def __init__(self, uow: UnitOfWorkPort) -> None:
        self._uow = uow

    async def get_statuses(
        self,
        user_id: uuid.UUID | None,
        default_budgets: LLMBudgetAmounts,
        now: datetime,
    ) -> list[LLMBudgetStatus]:
        """Where the user stands for each period with a budget: their own, else the default; none, no cap.

        The service (None) has no budget of its own: the defaults given are its budgets.
        """
        budgets = await self._uow.llm_budgets.get_list(user_id) if user_id else []

        own_budgets = {budget.period: budget.amount for budget in budgets}

        statuses = []
        for period in LLMBudgetPeriod:
            amount = own_budgets.get(period, default_budgets.get(period))
            if amount is None:
                continue

            starts_at, resets_at = get_period_bounds(period, now)

            spent = await self._uow.llm_usage.sum_cost(user_id, since=starts_at)

            statuses.append(
                LLMBudgetStatus(
                    period=period,
                    amount=amount,
                    is_default=period not in own_budgets,
                    spent=spent,
                    resets_at=resets_at,
                )
            )

        return statuses

    async def check(self, user_id: uuid.UUID | None, default_budgets: LLMBudgetAmounts, now: datetime) -> None:
        """Refuses a paid job to a user, or to the service (None), who spent their budget of a period.

        Called when a paid job is queued, then by the long jobs before each batch: the batch that crosses the budget is
        paid, and a playlist accepted just under it runs to its end, so the spend may end a little over it.

        Raises:
            LLMBudgetExceededError: If the spend of a period reached its budget; `retry_at` is the latest end of the
                periods exceeded. Its message holds no amount: the figures go to a warning log, for the owner.
        """
        statuses = await self.get_statuses(user_id, default_budgets, now)
        exceeded = [status for status in statuses if status.spent >= status.amount]

        for status in exceeded:
            logger.warning(
                f"LLM budget exceeded: {f'user {user_id}' if user_id else 'the service'}, {status.period} spend {status.spent} of {status.amount} USD",
                extra={
                    "user_id": str(user_id) if user_id else None,
                    "period": status.period.value,
                    "spent": str(status.spent),
                    "amount": str(status.amount),
                },
            )

        if exceeded:
            raise LLMBudgetExceededError(
                "The LLM budget of the period is used up",
                retry_at=max(status.resets_at for status in exceeded),
            )
