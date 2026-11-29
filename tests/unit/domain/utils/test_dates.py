from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.utils.dates import get_period_bounds


class TestGetPeriodBounds:
    @pytest.mark.parametrize(
        ("now", "expected_start", "expected_end"),
        [
            pytest.param(
                datetime(2026, 12, 3, 15, 42, tzinfo=UTC),
                datetime(2026, 12, 3, tzinfo=UTC),
                datetime(2026, 12, 4, tzinfo=UTC),
                id="midday",
            ),
            pytest.param(
                datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC),
                datetime(2026, 12, 31, tzinfo=UTC),
                datetime(2027, 1, 1, tzinfo=UTC),
                id="last_second_of_the_year",
            ),
        ],
    )
    def test__day(self, now: datetime, expected_start: datetime, expected_end: datetime) -> None:
        assert get_period_bounds(LLMBudgetPeriod.DAY, now) == (expected_start, expected_end)

    @pytest.mark.parametrize(
        ("now", "expected_start", "expected_end"),
        [
            pytest.param(
                datetime(2026, 11, 30, tzinfo=UTC),
                datetime(2026, 11, 30, tzinfo=UTC),
                datetime(2026, 12, 7, tzinfo=UTC),
                id="monday_midnight",
            ),
            pytest.param(
                datetime(2026, 12, 3, 15, 42, tzinfo=UTC),
                datetime(2026, 11, 30, tzinfo=UTC),
                datetime(2026, 12, 7, tzinfo=UTC),
                id="thursday_across_months",
            ),
            pytest.param(
                datetime(2026, 12, 6, 23, 59, 59, tzinfo=UTC),
                datetime(2026, 11, 30, tzinfo=UTC),
                datetime(2026, 12, 7, tzinfo=UTC),
                id="sunday_last_second",
            ),
        ],
    )
    def test__week(self, now: datetime, expected_start: datetime, expected_end: datetime) -> None:
        assert get_period_bounds(LLMBudgetPeriod.WEEK, now) == (expected_start, expected_end)

    def test__now_not_utc(self) -> None:
        # Monday 00:30 in Paris is still Sunday in UTC: the periods follow UTC.
        now = datetime(2026, 12, 7, 0, 30, tzinfo=timezone(timedelta(hours=1)))

        start, end = get_period_bounds(LLMBudgetPeriod.WEEK, now)

        assert (start, end) == (datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 7, tzinfo=UTC))
