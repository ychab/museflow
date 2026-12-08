from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import assert_never

from museflow.domain.enums import LLMBudgetPeriod


def get_period_bounds(period: LLMBudgetPeriod, now: datetime) -> tuple[datetime, datetime]:
    """The start and the end (excluded) of the calendar period holding `now`, in UTC."""
    day_start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    match period:
        case LLMBudgetPeriod.DAY:
            return day_start, day_start + timedelta(days=1)
        case LLMBudgetPeriod.WEEK:
            week_start = day_start - timedelta(days=day_start.weekday())
            return week_start, week_start + timedelta(weeks=1)
        case _:
            # A period added to the enum without a case here: mypy fails
            assert_never(period)
