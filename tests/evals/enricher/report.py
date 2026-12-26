from dataclasses import astuple
from dataclasses import dataclass
from decimal import Decimal
from statistics import mean

from rich.table import Table

from museflow.domain.value_objects.llm import LLMUsage

from tests.evals.enricher.scores import EnricherScores


@dataclass(frozen=True, kw_only=True)
class EnricherRun:
    scores: EnricherScores | None  # None when the reply was unusable: billed all the same
    usages: list[LLMUsage]

    @property
    def calls(self) -> int:
        return sum(usage.calls for usage in self.usages)

    @property
    def cost(self) -> Decimal:
        return sum((usage.cost for usage in self.usages), Decimal(0))


def build_report(runs: list[EnricherRun]) -> Table:
    """One row per run, then the mean and the range of each score, to compare with those of another model or prompt."""
    models = sorted({f"{usage.model} ({usage.reasoning_effort})" for run in runs for usage in run.usages})
    table = Table(title=f"Enricher: {', '.join(models)}")
    for column in ("Run", "Answered", "Macro", "Meso", "Locales", "Mood precision", "Mood recall", "Calls", "Cost"):
        table.add_column(column, justify="left" if column == "Run" else "right")

    for number, run in enumerate(runs, start=1):
        cells = [f"{score:.0%}" for score in astuple(run.scores)] if run.scores else ["failed"] + ["-"] * 5
        table.add_row(str(number), *cells, str(run.calls), f"${run.cost:.4f}")

    table.add_section()

    # Per score, its value in each run
    if columns := list(zip(*(astuple(run.scores) for run in runs if run.scores), strict=True)):
        table.add_row("Mean", *(f"{mean(column):.0%}" for column in columns))
        table.add_row("Min-max", *(f"{min(column):.0%}-{max(column):.0%}" for column in columns))

    total_cost = sum((run.cost for run in runs), Decimal(0))
    table.add_row("Total", *[""] * 6, str(sum(run.calls for run in runs)), f"${total_cost:.4f}")
    return table
