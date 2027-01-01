from datetime import datetime

from museflow.domain.types import ProviderPageErrorCodes

# --- User exceptions ---


class UserNotFoundError(Exception): ...


class UserAlreadyExistsError(Exception): ...


class UserEmailAlreadyExistsError(Exception): ...


class UserEmailUnchangedError(Exception):
    """The new email asked for is already the account's own."""


class UserClientSettingsLimitError(Exception):
    """The settings sent, merged with those of the account, are more than an account keeps."""


class UserInactiveError(Exception): ...


class UserInvalidCredentialsError(Exception): ...


class UserPasswordInvalidError(Exception):
    """The current password, asked again before a change or the deletion of the account, is wrong."""


class UserRegistrationNotAllowedError(Exception):
    """The address is not one of those that may open an account."""


class UserIdentityEmailUntrustedError(Exception):
    """The identity is new, and its provider does not host its address: it gets no account."""


class IdentityCodeInvalidError(Exception):
    """The identity provider refuses the code, or its answer is not for this login: start the login again."""


class IdentityProviderUnavailableError(Exception):
    """The identity provider can't be reached, or refuses our own credentials: its adapter logged why."""


class UserSessionInvalidError(Exception): ...


class UserSessionNotFoundError(Exception):
    """The session ended meanwhile: a logout, or a password change, passed between the check of the access token and
    the write."""


class EmailTokenInvalidError(Exception):
    """The link of an email is unknown, already used or expired: one answer for all, which tells nothing."""


# --- Rate limit exceptions ---


class RateLimitExceededError(Exception): ...


class RetryLaterError(Exception):
    """A refusal that ends at a known time: the same request may succeed from `retry_at` on."""

    def __init__(self, msg: str, retry_at: datetime) -> None:
        super().__init__(msg)
        self.retry_at = retry_at


class TooManyAttemptsError(RetryLaterError):
    """A rate limit of the authentication refuses the attempt until `retry_at`."""


class RateLimiterUnavailableError(Exception):
    """The shared rate limiter cannot answer: whether a hit is allowed is unknown."""


# --- Cache exceptions ---


class CacheUnavailableError(Exception):
    """The cache cannot answer: what it holds is unknown, and nothing new is kept."""


# --- Security exceptions ---


class TokenDecryptionError(Exception): ...


# --- Email exceptions ---


class EmailSendError(Exception):
    """The email server did not take the email: the user asks for it again."""


# --- Push exceptions ---


class PushEndpointRefusedError(Exception):
    """The endpoint is not at a push service the server may call. The message never holds it: whoever has an endpoint
    can address its device."""


class PushSendError(Exception):
    """A push service did not take a notification. The message never holds the endpoint, as above."""


class PushSubscriptionGoneError(PushSendError):
    """The push service no longer knows the subscription: the device unsubscribed, no push will reach it again."""


# --- Provider exceptions ---


class ProviderAuthTokenNotFoundError(Exception): ...


class ProviderExchangeCodeError(Exception): ...


class ProviderOAuthAuthorizationError(Exception): ...


class ProviderOAuthStateInvalidError(Exception): ...


class ProviderPageValidationError(Exception):
    def __init__(self, msg: str, code: ProviderPageErrorCodes | None = None) -> None:
        self.code = code
        super().__init__(msg)


class ProviderRateLimitExceededError(RateLimitExceededError): ...


class ProviderRequestError(Exception):
    """The provider still refuses or fails a call past its adapter's retries: the adapter logged why."""


class ProviderNoActiveDeviceError(Exception): ...


class ProviderPremiumRequiredError(Exception): ...


class ProviderPlaybackRefusedError(Exception):
    """The provider refuses a playback command, for no reason it tells: often what the device plays forbids it."""


class ProviderSearchQueryInvalidError(Exception): ...


# --- Advisor exceptions ---


class AdvisorRateLimitExceededError(RateLimitExceededError): ...


# --- Profiler exceptions ---


class TasteProfilerRateLimitExceededError(RateLimitExceededError): ...


class TasteProfileBuildError(Exception): ...


class TasteProfileBuildPausedError(Exception):
    def __init__(self, batch_index: int, total_batches: int, reason: str) -> None:
        self.batch_index = batch_index
        self.total_batches = total_batches
        self.reason = reason
        super().__init__(f"Build paused at batch {batch_index}/{total_batches} — {reason} — use --resume to continue")


class TasteProfileBuildInProgressError(Exception):
    """Another build holds the profile: it refused this one, or took the profile over from it."""


class TasteProfileAlreadyExistsError(Exception):
    """A finished profile holds the name: a new build would overwrite it from its first period."""


class TasteProfileRatedOnlyMismatchError(Exception):
    """A resume asks for another `rated_only` than the build it resumes: its saved periods hold the other's tracks."""


class TasteProfileNoSeedError(Exception): ...


class TasteProfileNotFoundError(Exception): ...


class TasteProfileStatusNotReadyError(Exception): ...


# --- Enricher exceptions ---


class EnricherRateLimitExceededError(RateLimitExceededError): ...


class EnricherUnavailableError(Exception):
    """The enricher cannot serve any batch (auth, credits, unknown model, no provider, outage): stop the run."""


class TrackEnrichmentError(Exception):
    """A single batch was rejected, e.g. for its content: the run goes on."""


class TrackEnrichmentAbortedError(Exception):
    def __init__(self, batch_index: int, total_batches: int, enriched_count: int, reason: str) -> None:
        self.batch_index = batch_index
        self.total_batches = total_batches
        self.enriched_count = enriched_count
        self.reason = reason
        super().__init__(
            f"Enrichment stopped at batch {batch_index}/{total_batches} after {enriched_count} track(s): {reason}"
        )


# --- Blacklist exceptions ---


class BlacklistItemNotFoundError(Exception): ...


# --- Track exceptions ---


class TrackNotFoundError(Exception): ...


class TrackNotLinkedError(Exception):
    """The track has no ID at the provider asked: it can't be played there."""


class RateScoreInvalidError(Exception): ...


class TrackLibraryEmptyError(Exception):
    """The user has no track a job reads: it would end with nothing to work from."""


# --- Playlist exceptions ---


class PlaylistNotFoundError(Exception): ...


class PlaylistNoTracksError(Exception): ...


class PlaylistVerdictNotApplicableError(Exception):
    """A history playlist takes no verdict: no advisor picked its tracks."""


# --- LLM budget exceptions ---


class LLMBudgetExceededError(RetryLaterError): ...


# --- Job exceptions ---


class JobNotFoundError(Exception): ...


class JobAlreadyActiveError(Exception): ...


class JobPublishError(Exception): ...


# --- Discovery exceptions ---


class DiscoveryTrackNoNewError(Exception): ...


class DiscoveryTasteStrategyError(Exception): ...


# --- File storage exceptions ---


class FileStorageKeyNotFoundError(Exception): ...


class FileStorageUnavailableError(Exception):
    """The storage did not answer, past the retries, or refused the call: a later try may pass."""


# --- Archive exceptions ---


class ArchiveError(Exception): ...


class ArchiveInvalidError(ArchiveError):
    """The file is not a zip archive, or one that can't be read: damaged, encrypted."""


class ArchiveTooLargeError(ArchiveError):
    """The archive, or what it extracts to, goes beyond a cap."""


class ArchiveEmptyError(ArchiveError):
    """A valid zip archive with no entry."""


# --- Streaming history exceptions ---


class StreamingHistoryError(Exception): ...


class StreamingHistoryFilesNotFoundError(StreamingHistoryError): ...


class StreamingHistoryInvalidFormatError(StreamingHistoryError): ...


class StreamingHistoryTooLargeError(StreamingHistoryError):
    """The export holds more plays and skips than an import takes."""
