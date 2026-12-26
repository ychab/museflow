from decimal import Decimal

import pytest
from rich.console import Console

from museflow.domain.enums import ReasoningEffort
from museflow.domain.value_objects.llm import LLMUsage

from tests.evals.enricher.report import EnricherRun
from tests.evals.enricher.report import build_report
from tests.evals.enricher.scores import EnricherScores


class TestBuildReport:
    @pytest.fixture
    def usage(self) -> LLMUsage:
        return LLMUsage(
            step="enricher",
            model="vendor/model",
            reasoning_effort=ReasoningEffort.LOW,
            calls=1,
            cost=Decimal("0.01"),
        )

    def test__nominal(self, usage: LLMUsage) -> None:
        scores = EnricherScores(answered=1, macro=0.9, meso=0.8, locales=1, mood_precision=0.5, mood_recall=0.4)
        scores_better = EnricherScores(answered=1, macro=1, meso=0.8, locales=1, mood_precision=0.5, mood_recall=0.6)
        console = Console(width=120)
        runs = [
            EnricherRun(scores=scores, usages=[usage]),
            EnricherRun(scores=None, usages=[usage]),
            EnricherRun(scores=scores_better, usages=[usage]),
        ]

        with console.capture() as capture:
            console.print(build_report(runs))

        rows = [[cell.strip() for cell in line.split("│")[1:-1]] for line in capture.get().splitlines() if "│" in line]
        assert "vendor/model (low)" in capture.get()
        assert rows == [
            ["1", "100%", "90%", "80%", "100%", "50%", "40%", "1", "$0.0100"],
            ["2", "failed", "-", "-", "-", "-", "-", "1", "$0.0100"],
            ["3", "100%", "100%", "80%", "100%", "50%", "60%", "1", "$0.0100"],
            ["Mean", "100%", "95%", "80%", "100%", "50%", "50%", "", ""],
            ["Min-max", "100%-100%", "90%-100%", "80%-80%", "100%-100%", "50%-50%", "40%-60%", "", ""],
            ["Total", "", "", "", "", "", "", "3", "$0.0300"],
        ]

    def test__every_run_failed(self, usage: LLMUsage) -> None:
        console = Console(width=120)

        with console.capture() as capture:
            console.print(build_report([EnricherRun(scores=None, usages=[usage])]))

        rows = [[cell.strip() for cell in line.split("│")[1:-1]] for line in capture.get().splitlines() if "│" in line]
        assert rows == [
            ["1", "failed", "-", "-", "-", "-", "-", "1", "$0.0100"],
            ["Total", "", "", "", "", "", "", "1", "$0.0100"],
        ]
