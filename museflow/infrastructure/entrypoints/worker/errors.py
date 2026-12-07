from typing import Final

from museflow.domain.exceptions import ArchiveError
from museflow.domain.exceptions import DiscoveryTasteStrategyError
from museflow.domain.exceptions import DiscoveryTrackNoNewError
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import PlaylistNoTracksError
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import RateLimitExceededError
from museflow.domain.exceptions import StreamingHistoryError
from museflow.domain.exceptions import TasteProfileBuildError
from museflow.domain.exceptions import TasteProfileBuildInProgressError
from museflow.domain.exceptions import TasteProfileBuildPausedError
from museflow.domain.exceptions import TasteProfileNoSeedError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileRatedOnlyMismatchError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.domain.exceptions import TrackEnrichmentAbortedError
from museflow.domain.exceptions import UserNotFoundError

# The errors a job may meet in a normal run, which their message explains: the job fails, the task ends normally. No
# operator has anything to do with them, so no traceback and no dead letter, kept for the unexpected ones.
EXPECTED_JOB_ERRORS: Final[tuple[type[Exception], ...]] = (
    UserNotFoundError,
    LLMBudgetExceededError,
    RateLimitExceededError,
    ProviderAuthTokenNotFoundError,
    StreamingHistoryError,
    ArchiveError,
    TrackEnrichmentAbortedError,
    TasteProfileBuildPausedError,
    TasteProfileBuildError,
    TasteProfileBuildInProgressError,
    TasteProfileNoSeedError,
    TasteProfileNotFoundError,
    TasteProfileStatusNotReadyError,
    TasteProfileRatedOnlyMismatchError,
    DiscoveryTrackNoNewError,
    DiscoveryTasteStrategyError,
    PlaylistNoTracksError,
)
