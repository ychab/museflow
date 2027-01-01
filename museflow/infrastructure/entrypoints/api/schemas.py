"""The schemas every version of the API shares: its errors, its paging parameters, its health check."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class ProblemCode(StrEnum):
    """Which problem an error body answers, stable for a client to switch on: its `detail` is English prose.

    A code a job error shares a meaning with has the same value as its `JobErrorCode`: one translation for both.
    """

    # --- Request ---
    VALIDATION_ERROR = "validation_error"  # a field failed validation: `errors` says which
    REQUEST_MALFORMED = "request_malformed"  # a body that can't be parsed, such as a broken multipart
    NOT_FOUND = "not_found"  # no route at this path
    METHOD_NOT_ALLOWED = "method_not_allowed"  # the path exists, not with this method
    HTTP_ERROR = "http_error"  # any other error raised by the framework
    UNEXPECTED = "unexpected"  # a bug: the logs hold the traceback
    TRACK_CURSOR_INVALID = "track_cursor_invalid"  # not a cursor this API gave: start from the first page
    RATING_RANGE_INVALID = "rating_range_invalid"  # the lowest rating is above the highest
    TIER_NOT_APPLICABLE = "tier_not_applicable"  # a tier sent with another tag than the genres
    ARTIST_FILTER_NOT_APPLICABLE = "artist_filter_not_applicable"  # an artist sent with the discovery tracks
    # --- Authentication: an expired access token is refreshed, the others log out ---
    NOT_AUTHENTICATED = "not_authenticated"  # no access token sent
    ACCESS_TOKEN_EXPIRED = "access_token_expired"
    ACCESS_TOKEN_INVALID = "access_token_invalid"
    USER_SESSION_ENDED = "user_session_ended"  # logged out, or the user deleted, before the access token expired
    REFRESH_TOKEN_INVALID = "refresh_token_invalid"
    CREDENTIALS_INVALID = "credentials_invalid"  # the email or the password of a login is wrong
    ACCOUNT_INACTIVE = "account_inactive"
    PASSWORD_WRONG = "password_wrong"  # the current password, asked to change the account
    GOOGLE_LOGIN_NOT_CONFIGURED = "google_login_not_configured"  # this server has no login with Google: don't offer it
    IDENTITY_CODE_INVALID = "identity_code_invalid"  # refused by Google, used or expired: start the login again
    IDENTITY_EMAIL_UNTRUSTED = (
        "identity_email_untrusted"  # Google doesn't host the address: register or log in by email
    )
    IDENTITY_PROVIDER_UNAVAILABLE = "identity_provider_unavailable"  # Google can't answer
    TOO_MANY_ATTEMPTS = "too_many_attempts"  # a rate limit, until `Retry-After`
    AUTHENTICATION_UNAVAILABLE = "authentication_unavailable"  # the rate limiter can't answer
    # --- Account ---
    EMAIL_TAKEN = "email_taken"
    REGISTRATION_NOT_ALLOWED = "registration_not_allowed"  # the address may not open an account on this server
    EMAIL_UNCHANGED = "email_unchanged"
    CLIENT_SETTINGS_LIMIT = "client_settings_limit"  # too many once merged: remove some first
    EMAIL_UNAVAILABLE = "email_unavailable"  # the email could not be sent
    LINK_INVALID = "link_invalid"  # a link of an email, unknown, used or expired
    # --- Push ---
    PUSH_NOT_CONFIGURED = "push_not_configured"  # this server sends no push: don't offer it
    PUSH_ENDPOINT_REFUSED = "push_endpoint_refused"  # not an address of a push service the server knows
    # --- Provider ---
    REDIRECT_URI_NOT_ALLOWED = "redirect_uri_not_allowed"  # not a URI registered with the provider
    OAUTH_STATE_INVALID = "oauth_state_invalid"
    OAUTH_CODE_EXCHANGE_FAILED = "oauth_code_exchange_failed"
    PROVIDER_NOT_CONNECTED = "provider_not_connected"
    PROVIDER_BUSY = "provider_busy"  # the provider rate limits us: nothing was changed
    PROVIDER_FAILED = "provider_failed"  # the provider failed past the retries: nothing was changed
    PROVIDER_NO_ACTIVE_DEVICE = "provider_no_active_device"  # start a track in the provider's app, then try again
    PROVIDER_PREMIUM_REQUIRED = "provider_premium_required"  # the account can't be controlled from here
    PROVIDER_PLAYBACK_REFUSED = "provider_playback_refused"  # by the device or what it plays, for no reason given
    # --- Jobs and the objects of the user ---
    LLM_BUDGET_EXCEEDED = "llm_budget_exceeded"  # the LLM quota of the period, until `Retry-After`
    JOB_NOT_FOUND = "job_not_found"
    JOB_ALREADY_ACTIVE = "job_already_active"  # a job of this kind is pending or running
    TASTE_PROFILE_NOT_FOUND = "taste_profile_not_found"
    TASTE_PROFILE_ALREADY_EXISTS = "taste_profile_already_exists"
    TASTE_PROFILE_NOT_READY = "taste_profile_not_ready"  # still building
    TASTE_PROFILE_RATED_ONLY_MISMATCH = "taste_profile_rated_only_mismatch"  # resumed with the other track scope
    TASTE_BUILD_IN_PROGRESS = "taste_build_in_progress"
    TASTE_NO_SEED = "taste_no_seed"  # no track to build the profile from
    PLAYLIST_NOT_FOUND = "playlist_not_found"
    PLAYLIST_VERDICT_NOT_APPLICABLE = "playlist_verdict_not_applicable"  # a history playlist
    TRACK_NOT_FOUND = "track_not_found"
    TRACK_NOT_LINKED = "track_not_linked"  # the provider asked has no known version of it
    TRACK_LIBRARY_EMPTY = "track_library_empty"
    BLACKLIST_ENTRY_NOT_FOUND = "blacklist_entry_not_found"
    # --- Upload ---
    ARCHIVE_INVALID = "archive_invalid"  # not a readable zip
    ARCHIVE_TOO_LARGE = "archive_too_large"
    ARCHIVE_EMPTY = "archive_empty"
    STORAGE_UNAVAILABLE = "storage_unavailable"  # the file could not be stored: nothing was queued
    HISTORY_FILES_NOT_FOUND = "history_files_not_found"  # the zip holds no streaming history file


class ProblemDetails(BaseModel):
    """An error body, as RFC 9457 describes it."""

    # No URI per problem yet: `about:blank` says the title is the HTTP status phrase
    type: str = "about:blank"
    title: str
    status: int
    detail: str
    instance: str
    # An extension member: the problem, for a client to switch on
    code: ProblemCode
    # The fields that failed validation (422 only): each holds the input it got, of any JSON type
    errors: list[dict[str, Any]] | None = None


class PageParams(BaseModel):
    limit: int
    offset: int


class HealthCheckResponse(BaseModel):
    status: str
    database: str
