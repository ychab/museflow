from polyfactory import PostGenerated
from polyfactory import Use
from polyfactory.factories.dataclass_factory import DataclassFactory

from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.domain.value_objects.taste import PeriodTrack

from tests.unit.factories.entities.track import UserTrackFactory


class PeriodTrackFactory(DataclassFactory[PeriodTrack]):
    __model__ = PeriodTrack

    user_track = Use(UserTrackFactory.build)
    # A track seeds a period it was played in
    plays = Use(DataclassFactory.__random__.randint, 1, 10)


class ListeningPeriodFactory(DataclassFactory[ListeningPeriod]):
    __model__ = ListeningPeriod

    tracks = Use(PeriodTrackFactory.batch, size=3)
    # Every play of the period, at least those of its tracks
    plays = PostGenerated(lambda _name, values: sum(track.plays for track in values["tracks"]))
