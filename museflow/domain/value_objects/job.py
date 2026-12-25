from dataclasses import dataclass
from datetime import datetime

from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import ProgressStep


@dataclass(frozen=True, kw_only=True)
class JobError:
    """Why a job failed, and from when posting it again may succeed (None: no known time)."""

    code: JobErrorCode
    retry_at: datetime | None = None


@dataclass(frozen=True, kw_only=True)
class JobProgress:
    """The step a running job is at: counts only, never what it handles."""

    step: ProgressStep
    attempt: int | None = None  # in a flow that runs its steps over several attempts
    done: int | None = None  # out of `total`, both None for a step without a count
    total: int | None = None
