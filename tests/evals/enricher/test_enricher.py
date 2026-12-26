from collections.abc import AsyncGenerator

import pytest
from rich.console import Console

from museflow.application.ports.enricher import TrackEnricherPort
from museflow.domain.enums import EnrichField
from museflow.domain.exceptions import TrackEnrichmentError
from museflow.infrastructure.entrypoints.wiring import Wiring

from tests.evals.enricher.dataset import load_references
from tests.evals.enricher.report import EnricherRun
from tests.evals.enricher.report import build_report
from tests.evals.enricher.scores import EnricherScores
from tests.evals.enricher.scores import score_enrichments


@pytest.mark.openrouter_eval
class TestEnricherEval:
    """
    Scores the enricher's answers on well-known public tracks: the result is the table printed, not the test passing.

    No score fails the test: between two runs of one model they move about as much as between two models, so only the
    ranges of several runs compare (docs/technical/llm-pipeline.md).

    Warning:
        Each run is a paid call. NOT run by default.

    To run:
        make eval-enricher
    """

    @pytest.fixture
    async def enricher(self) -> AsyncGenerator[TrackEnricherPort]:
        # The real wiring, without a unit of work: its engine never connects, so nothing is read nor saved
        async with Wiring.open() as wiring, wiring.build_enricher() as enricher:
            yield enricher

    async def test__enrich_tracks(
        self,
        enricher: TrackEnricherPort,
        pytestconfig: pytest.Config,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        tracks_referenced = [(reference.to_track(), reference) for reference in load_references()]
        tracks = [track for track, _ in tracks_referenced]
        references = {track.id: reference for track, reference in tracks_referenced}
        runs: list[EnricherRun] = []
        errors: list[str] = []

        # Printed whatever happens: the runs done before an outage are paid
        try:
            for _ in range(pytestconfig.getoption("--eval-runs")):
                scores: EnricherScores | None = None

                try:
                    enrichments = await enricher.enrich_tracks(tracks, fields=frozenset(EnrichField))
                    scores = score_enrichments(references, enrichments)
                except TrackEnrichmentError as e:
                    # A failed run is a result too: the next one goes on
                    errors.append(str(e))
                finally:
                    runs.append(EnricherRun(scores=scores, usages=enricher.pop_usages()))
        finally:
            with capsys.disabled():
                Console(width=120).print("", build_report(runs))

        assert not errors
