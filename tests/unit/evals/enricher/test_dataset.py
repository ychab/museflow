from collections import Counter

from pydantic import ValidationError

import pytest

from museflow.domain.const import GENRE_MACRO_TAGS
from museflow.domain.const import GENRE_MESO_TAGS
from museflow.domain.enums import GenreTag

from tests.evals.enricher.dataset import load_references
from tests.unit.factories.evals import TrackReferenceFactory


class TestTrackReference:
    def test__macro__not_a_macro(self) -> None:
        with pytest.raises(ValidationError, match="Not a macro genre: punk"):
            TrackReferenceFactory.build(macro=GenreTag.PUNK)

    def test__mesos__not_a_meso(self) -> None:
        with pytest.raises(ValidationError, match="Not meso genres: rock"):
            TrackReferenceFactory.build(mesos=[GenreTag.PUNK, GenreTag.ROCK])


class TestLoadReferences:
    def test__nominal(self) -> None:
        references = load_references()

        # One track is then one point of a score
        assert len(references) == 100
        fingerprints = Counter(reference.to_track().fingerprint for reference in references)
        assert [fingerprint for fingerprint, count in fingerprints.items() if count > 1] == []
        assert {reference.macro for reference in references} == set(GENRE_MACRO_TAGS)
        assert {meso for reference in references for meso in reference.mesos} == set(GENRE_MESO_TAGS)
