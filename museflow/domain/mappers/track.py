from typing import assert_never

from museflow.domain.enums import SourceFilter
from museflow.domain.enums import TrackSource


def to_track_source(source_filter: SourceFilter) -> TrackSource | None:
    """The source a filter keeps; None for every source, no filter."""
    match source_filter:
        case SourceFilter.HISTORY:
            return TrackSource.HISTORY
        case SourceFilter.DISCOVERY:
            return TrackSource.DISCOVERY
        case SourceFilter.ALL:
            return None
        case _:
            # A filter added to the enum without a case here: mypy fails
            assert_never(source_filter)
