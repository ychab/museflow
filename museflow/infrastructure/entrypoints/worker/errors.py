from typing import Final

from museflow.domain.enums import JobErrorCode
from museflow.domain.exceptions import ArchiveError
from museflow.domain.exceptions import DiscoveryTasteStrategyError
from museflow.domain.exceptions import DiscoveryTrackNoNewError
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import PlaylistNoTracksError
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import RateLimitExceededError
from museflow.domain.exceptions import RetryLaterError
from museflow.domain.exceptions import StreamingHistoryFilesNotFoundError
from museflow.domain.exceptions import StreamingHistoryInvalidFormatError
from museflow.domain.exceptions import StreamingHistoryTooLargeError
from museflow.domain.exceptions import TasteProfileBuildError
from museflow.domain.exceptions import TasteProfileBuildInProgressError
from museflow.domain.exceptions import TasteProfileBuildPausedError
from museflow.domain.exceptions import TasteProfileNoSeedError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileRatedOnlyMismatchError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.domain.exceptions import UserNotFoundError
from museflow.domain.value_objects.job import JobError

# The errors a job may meet in a normal run, by the code the client reads: the job fails, the task ends normally. No
# operator has anything to do with them, so no traceback and no dead letter, kept for the unexpected ones.
_JOB_ERROR_CODES: Final[dict[type[Exception], JobErrorCode]] = {
    UserNotFoundError: JobErrorCode.USER_NOT_FOUND,
    LLMBudgetExceededError: JobErrorCode.LLM_BUDGET_EXCEEDED,
    RateLimitExceededError: JobErrorCode.RATE_LIMITED,
    ProviderAuthTokenNotFoundError: JobErrorCode.PROVIDER_NOT_CONNECTED,
    ArchiveError: JobErrorCode.ARCHIVE_INVALID,
    StreamingHistoryTooLargeError: JobErrorCode.ARCHIVE_INVALID,
    StreamingHistoryFilesNotFoundError: JobErrorCode.HISTORY_FILES_NOT_FOUND,
    StreamingHistoryInvalidFormatError: JobErrorCode.HISTORY_INVALID_FORMAT,
    TasteProfileBuildPausedError: JobErrorCode.TASTE_BUILD_PAUSED,
    TasteProfileBuildError: JobErrorCode.TASTE_BUILD_FAILED,
    TasteProfileBuildInProgressError: JobErrorCode.TASTE_BUILD_IN_PROGRESS,
    TasteProfileNotFoundError: JobErrorCode.TASTE_PROFILE_NOT_FOUND,
    TasteProfileStatusNotReadyError: JobErrorCode.TASTE_PROFILE_NOT_READY,
    TasteProfileRatedOnlyMismatchError: JobErrorCode.TASTE_PROFILE_RATED_ONLY_MISMATCH,
    TasteProfileNoSeedError: JobErrorCode.TASTE_NO_SEED,
    DiscoveryTrackNoNewError: JobErrorCode.DISCOVERY_NO_NEW_TRACKS,
    DiscoveryTasteStrategyError: JobErrorCode.DISCOVERY_STRATEGY_FAILED,
    PlaylistNoTracksError: JobErrorCode.PLAYLIST_NO_TRACKS,
}


def to_job_error(exception: Exception) -> JobError | None:
    """The error of a job failed by `exception`, None when it is not expected.

    A subclass gets the code of its closest mapped parent.
    """
    code = next((_JOB_ERROR_CODES[cls] for cls in type(exception).__mro__ if cls in _JOB_ERROR_CODES), None)
    if code is None:
        return None

    retry_at = exception.retry_at if isinstance(exception, RetryLaterError) else None
    return JobError(code=code, retry_at=retry_at)
