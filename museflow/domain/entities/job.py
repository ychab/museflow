import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from typing import Any

from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.value_objects.job import JobError
from museflow.domain.value_objects.job import JobProgress


@dataclass(frozen=True, kw_only=True)
class Job:
    """A flow a worker runs in the background for a user, and what the user can follow of it."""

    id: uuid.UUID = field(default_factory=uuid.uuid4)
    user_id: uuid.UUID
    kind: JobKind
    status: JobStatus = JobStatus.PENDING

    # JSON objects: what the job runs on (its options), then what it returns (its report)
    input: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: JobError | None = None

    # Only while it runs, when known: kept apart from the job, which is saved without it
    progress: JobProgress | None = None

    # The trace of the request that queued it, carried to its task across the outbox: opaque to the application
    trace_context: str | None = None

    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        """Not ended yet: waiting in the queue, or taken by a worker."""
        return self.status in (JobStatus.PENDING, JobStatus.RUNNING)
