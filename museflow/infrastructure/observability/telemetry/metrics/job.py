from typing import Final

from opentelemetry import metrics
from opentelemetry.metrics import Counter
from opentelemetry.metrics import Histogram
from opentelemetry.metrics import Meter
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE

from museflow.domain.entities.job import Job
from museflow.domain.enums import JobErrorCode


class JobMetrics:
    _meter: Final[Meter] = metrics.get_meter("museflow")

    _KIND: Final[str] = "museflow.job.kind"
    _STATUS: Final[str] = "museflow.job.status"

    _ended: Final[Counter] = _meter.create_counter(
        "museflow.job.ended",
        unit="{job}",
        description="Jobs ended, done or failed",
    )
    _duration: Final[Histogram] = _meter.create_histogram(
        "museflow.job.duration",
        unit="s",
        description="From the first start of a job to its end",
        # From a playlist of the history, in seconds, to the many LLM calls of a taste build
        explicit_bucket_boundaries_advisory=(1, 5, 15, 30, 60, 120, 300, 600, 1200, 1800),
    )
    _wait: Final[Histogram] = _meter.create_histogram(
        "museflow.job.wait",
        unit="s",
        description="From the request of a job to its first start",
        # From a job relayed at once to one behind others in its queue
        explicit_bucket_boundaries_advisory=(0.1, 0.5, 1, 5, 15, 60, 300),
    )

    # The dates below are never None: the statements that start and end a job set them. No guard, which could only
    # fail a job for the sake of its metric.

    @classmethod
    def record_started(cls, job: Job) -> None:
        """Call it on the first start only: a resumed job has waited once."""
        wait = job.started_at - job.created_at  # type: ignore[operator]
        cls._wait.record(wait.total_seconds(), {cls._KIND: job.kind})

    @classmethod
    def record_ended(cls, job: Job) -> None:
        attributes = {cls._KIND: job.kind, cls._STATUS: job.status}

        cls._ended.add(1, {**attributes, ERROR_TYPE: job.error.code} if job.error else attributes)

        # A stalled job ends when the sweep finds it, long after its work stopped: no duration of the work
        if job.error and job.error.code == JobErrorCode.STALLED:
            return
        duration = job.finished_at - job.started_at  # type: ignore[operator]
        cls._duration.record(duration.total_seconds(), attributes)
