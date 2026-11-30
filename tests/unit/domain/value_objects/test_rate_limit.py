from datetime import timedelta

import pytest

from museflow.domain.value_objects.rate_limit import RateLimit


class TestRateLimit:
    def test__interval(self) -> None:
        limit = RateLimit(hits=10, period=timedelta(minutes=15))
        assert limit.interval == timedelta(seconds=90)

    @pytest.mark.parametrize("hits", [0, -1])
    def test__hits__not_positive(self, hits: int) -> None:
        with pytest.raises(ValueError, match=f"A rate limit allows at least one hit, got {hits}"):
            RateLimit(hits=hits, period=timedelta(minutes=1))

    @pytest.mark.parametrize("period", [timedelta(0), timedelta(seconds=-1)])
    def test__period__not_positive(self, period: timedelta) -> None:
        with pytest.raises(ValueError, match="A rate limit has a positive period"):
            RateLimit(hits=1, period=period)
