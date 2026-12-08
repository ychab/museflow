from dataclasses import dataclass
from datetime import datetime

from museflow.domain.enums import JobErrorCode


@dataclass(frozen=True, kw_only=True)
class JobError:
    """Why a job failed, and from when posting it again may succeed (None: no known time)."""

    code: JobErrorCode
    retry_at: datetime | None = None
