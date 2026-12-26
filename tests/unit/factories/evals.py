from polyfactory.factories.pydantic_factory import ModelFactory

from museflow.domain.enums import GenreTag

from tests.evals.enricher.dataset import TrackReference


class TrackReferenceFactory(ModelFactory[TrackReference]):
    __model__ = TrackReference

    # The tier of a genre is checked by a validator, which polyfactory does not read
    macro = GenreTag.ROCK
    mesos = [GenreTag.PUNK]
