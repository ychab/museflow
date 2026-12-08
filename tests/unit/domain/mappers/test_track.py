import pytest

from museflow.domain.enums import SourceFilter
from museflow.domain.enums import TrackSource
from museflow.domain.mappers.track import to_track_source


class TestToTrackSource:
    @pytest.mark.parametrize(
        ("source_filter", "expected"),
        [
            pytest.param(SourceFilter.ALL, None, id="all"),
            pytest.param(SourceFilter.HISTORY, TrackSource.HISTORY, id="history"),
            pytest.param(SourceFilter.DISCOVERY, TrackSource.DISCOVERY, id="discovery"),
        ],
    )
    def test__nominal(self, source_filter: SourceFilter, expected: TrackSource | None) -> None:
        assert to_track_source(source_filter) == expected
