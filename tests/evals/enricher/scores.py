import uuid
from dataclasses import dataclass

from museflow.domain.value_objects.track import TrackEnrichment

from tests.evals.enricher.dataset import TrackReference


@dataclass(frozen=True, kw_only=True)
class EnricherScores:
    """The scores of one run, as shares from 0 to 1.

    A track without an answer is wrong everywhere but in the mood precision, which only counts the moods given.
    """

    answered: float
    macro: float
    meso: float
    locales: float  # exactly the right set
    mood_precision: float  # of the moods given, those in the reference
    mood_recall: float  # of the moods in the reference, those given


def score_enrichments(
    references: dict[uuid.UUID, TrackReference],
    enrichments: list[TrackEnrichment],
) -> EnricherScores:
    """Scores the answers against the references, keyed by the id of the track sent."""
    enrichment_by_id = {enrichment.track_id: enrichment for enrichment in enrichments}
    answered = macro = meso = locales = 0
    moods_given = moods_expected = moods_right = 0

    for track_id, reference in references.items():
        moods_expected += len(set(reference.moods))

        enrichment = enrichment_by_id.get(track_id)
        if enrichment is None:
            continue

        answered += 1
        macro += reference.macro in enrichment.genres
        meso += not set(reference.mesos).isdisjoint(enrichment.genres)
        # None is no usable answer, unlike an empty list
        locales += enrichment.locales is not None and set(enrichment.locales) == set(reference.locales)
        moods_given += len(set(enrichment.moods))
        moods_right += len(set(enrichment.moods) & set(reference.moods))

    total = len(references)
    return EnricherScores(
        answered=answered / total,
        macro=macro / total,
        meso=meso / total,
        locales=locales / total,
        mood_precision=moods_right / moods_given if moods_given else 0.0,
        mood_recall=moods_right / moods_expected,
    )
