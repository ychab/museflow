from datetime import UTC
from datetime import datetime

from museflow.domain.enums import JobErrorCode
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import StreamingHistoryTooLargeError
from museflow.domain.value_objects.job import JobError
from museflow.infrastructure.entrypoints.worker.errors import to_job_error


class TestToJobError:
    def test__retry_later__retry_at(self) -> None:
        retry_at = datetime(2026, 1, 2, tzinfo=UTC)

        job_error = to_job_error(LLMBudgetExceededError("Budget spent", retry_at=retry_at))

        assert job_error == JobError(code=JobErrorCode.LLM_BUDGET_EXCEEDED, retry_at=retry_at)

    def test__subclass__parent_code(self) -> None:
        job_error = to_job_error(ProviderRateLimitExceededError("Too many calls"))

        assert job_error == JobError(code=JobErrorCode.RATE_LIMITED)

    def test__history_too_large__archive_invalid(self) -> None:
        job_error = to_job_error(StreamingHistoryTooLargeError("Too many plays"))

        assert job_error == JobError(code=JobErrorCode.ARCHIVE_INVALID)
