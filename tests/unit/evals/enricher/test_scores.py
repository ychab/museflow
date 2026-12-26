import uuid

from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag

from tests.evals.enricher.scores import EnricherScores
from tests.evals.enricher.scores import score_enrichments
from tests.unit.factories.evals import TrackReferenceFactory
from tests.unit.factories.value_objects.track import TrackEnrichmentFactory


class TestScoreEnrichments:
    def test__nominal(self) -> None:
        right_id, wrong_id, unanswered_id, instrumental_id = (uuid.uuid4() for _ in range(4))
        references = {
            right_id: TrackReferenceFactory.build(
                macro=GenreTag.HIP_HOP,
                mesos=[GenreTag.RAP, GenreTag.TRAP],
                locales=["fr", "en"],
                moods=[MoodTag.DARK, MoodTag.ENERGETIC],
            ),
            wrong_id: TrackReferenceFactory.build(
                macro=GenreTag.ROCK, mesos=[GenreTag.PUNK], locales=["en"], moods=[MoodTag.UPBEAT]
            ),
            unanswered_id: TrackReferenceFactory.build(moods=[MoodTag.CHILL]),
            instrumental_id: TrackReferenceFactory.build(
                macro=GenreTag.JAZZ, mesos=[GenreTag.BEBOP], locales=[], moods=[MoodTag.FOCUS]
            ),
        }

        scores = score_enrichments(
            references,
            [
                TrackEnrichmentFactory.build(
                    track_id=right_id,
                    genres=[GenreTag.HIP_HOP, GenreTag.TRAP],
                    locales=["en", "fr"],
                    moods=[MoodTag.DARK, MoodTag.PARTY],
                ),
                TrackEnrichmentFactory.build(
                    track_id=wrong_id,
                    genres=[GenreTag.POP, GenreTag.SYNTH_POP],
                    locales=["en", "es"],
                    moods=[MoodTag.DARK],
                ),
                TrackEnrichmentFactory.build(
                    track_id=instrumental_id,
                    genres=[GenreTag.JAZZ, GenreTag.NU_JAZZ],
                    locales=[],
                    moods=[MoodTag.FOCUS],
                ),
            ],
        )

        assert scores == EnricherScores(
            answered=0.75,
            macro=0.5,
            meso=0.25,
            locales=0.5,
            mood_precision=0.5,  # 2 of the 4 given
            mood_recall=0.4,  # 2 of the 5 expected
        )

    def test__locales__no_usable_answer(self) -> None:
        track_id = uuid.uuid4()

        scores = score_enrichments(
            {track_id: TrackReferenceFactory.build(locales=[])},
            [TrackEnrichmentFactory.build(track_id=track_id, locales=None)],
        )

        assert scores.locales == 0

    def test__no_answer(self) -> None:
        scores = score_enrichments({uuid.uuid4(): TrackReferenceFactory.build()}, [])

        assert scores == EnricherScores(answered=0, macro=0, meso=0, locales=0, mood_precision=0, mood_recall=0)
