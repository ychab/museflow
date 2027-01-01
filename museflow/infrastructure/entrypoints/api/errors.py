import logging
from dataclasses import dataclass
from dataclasses import field
from email.utils import format_datetime
from http import HTTPStatus
from typing import Any
from typing import Final

from fastapi import FastAPI
from fastapi import Request
from fastapi import status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from museflow.domain.exceptions import ArchiveEmptyError
from museflow.domain.exceptions import ArchiveInvalidError
from museflow.domain.exceptions import ArchiveTooLargeError
from museflow.domain.exceptions import BlacklistItemNotFoundError
from museflow.domain.exceptions import EmailSendError
from museflow.domain.exceptions import EmailTokenInvalidError
from museflow.domain.exceptions import FileStorageUnavailableError
from museflow.domain.exceptions import IdentityCodeInvalidError
from museflow.domain.exceptions import IdentityProviderUnavailableError
from museflow.domain.exceptions import JobAlreadyActiveError
from museflow.domain.exceptions import JobNotFoundError
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import PlaylistVerdictNotApplicableError
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import ProviderExchangeCodeError
from museflow.domain.exceptions import ProviderNoActiveDeviceError
from museflow.domain.exceptions import ProviderOAuthStateInvalidError
from museflow.domain.exceptions import ProviderPlaybackRefusedError
from museflow.domain.exceptions import ProviderPremiumRequiredError
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
from museflow.domain.exceptions import PushEndpointRefusedError
from museflow.domain.exceptions import RateLimiterUnavailableError
from museflow.domain.exceptions import RetryLaterError
from museflow.domain.exceptions import StreamingHistoryFilesNotFoundError
from museflow.domain.exceptions import TasteProfileAlreadyExistsError
from museflow.domain.exceptions import TasteProfileBuildInProgressError
from museflow.domain.exceptions import TasteProfileNoSeedError
from museflow.domain.exceptions import TasteProfileNotFoundError
from museflow.domain.exceptions import TasteProfileRatedOnlyMismatchError
from museflow.domain.exceptions import TasteProfileStatusNotReadyError
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.exceptions import TrackLibraryEmptyError
from museflow.domain.exceptions import TrackNotFoundError
from museflow.domain.exceptions import TrackNotLinkedError
from museflow.domain.exceptions import UserAlreadyExistsError
from museflow.domain.exceptions import UserClientSettingsLimitError
from museflow.domain.exceptions import UserEmailAlreadyExistsError
from museflow.domain.exceptions import UserEmailUnchangedError
from museflow.domain.exceptions import UserIdentityEmailUntrustedError
from museflow.domain.exceptions import UserInactiveError
from museflow.domain.exceptions import UserInvalidCredentialsError
from museflow.domain.exceptions import UserPasswordInvalidError
from museflow.domain.exceptions import UserRegistrationNotAllowedError
from museflow.domain.exceptions import UserSessionInvalidError
from museflow.domain.exceptions import UserSessionNotFoundError
from museflow.infrastructure.entrypoints.api.const import REQUEST_ID_HEADER
from museflow.infrastructure.entrypoints.api.exceptions import AccessTokenExpiredError
from museflow.infrastructure.entrypoints.api.exceptions import AccessTokenInvalidError
from museflow.infrastructure.entrypoints.api.exceptions import ArtistFilterNotApplicableError
from museflow.infrastructure.entrypoints.api.exceptions import GoogleLoginNotConfiguredError
from museflow.infrastructure.entrypoints.api.exceptions import PushNotConfiguredError
from museflow.infrastructure.entrypoints.api.exceptions import RatingRangeInvalidError
from museflow.infrastructure.entrypoints.api.exceptions import RedirectUriNotAllowedError
from museflow.infrastructure.entrypoints.api.exceptions import TierNotApplicableError
from museflow.infrastructure.entrypoints.api.exceptions import TrackCursorInvalidError
from museflow.infrastructure.entrypoints.api.exceptions import UserSessionEndedError
from museflow.infrastructure.entrypoints.api.schemas import ProblemCode
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.observability.loggers.context import request_id_var

logger = logging.getLogger(__name__)

# The OpenAPI answers of the account routes
INACTIVE_ACCOUNT_RESPONSE: Final[dict[str, Any]] = {"model": ProblemDetails, "description": "The account is inactive"}
INVALID_LINK_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "The link is unknown, already used or expired",
}
EMAIL_TAKEN_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "The address got an account since the link was sent",
}
WRONG_PASSWORD_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "The current password is wrong, or the account is inactive",
}
RATE_LIMITER_UNAVAILABLE_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "The rate limiter is unavailable: the request is refused rather than unlimited",
}
EMAIL_UNAVAILABLE_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "The email could not be sent, or the rate limiter is unavailable",
}

PUSH_NOT_CONFIGURED_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "Push is not configured on this server",
}

# The OpenAPI answer of every route: declared, it replaces the framework's own schema, which is not the body sent
VALIDATION_ERROR_RESPONSE: Final[dict[str, Any]] = {"model": ProblemDetails, "description": "The request is invalid"}

# The OpenAPI answers of a route that needs a logged-in user
AUTHENTICATION_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_401_UNAUTHORIZED: {
        "model": ProblemDetails,
        "description": "The access token is missing, invalid or expired, or its session has ended",
    },
    status.HTTP_403_FORBIDDEN: INACTIVE_ACCOUNT_RESPONSE,
}

# The OpenAPI answer of a route counted by a rate limit
TOO_MANY_ATTEMPTS_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "Too many attempts lately",
    "headers": {"Retry-After": {"description": "When to try again, as an HTTP date", "schema": {"type": "string"}}},
}

# The OpenAPI answer of a route that queues a paid job
LLM_BUDGET_EXCEEDED_RESPONSE: Final[dict[str, Any]] = {
    "model": ProblemDetails,
    "description": "The user's LLM quota of the period is used up",
    "headers": {
        "Retry-After": {"description": "When the quota is renewed, as an HTTP date", "schema": {"type": "string"}}
    },
}


@dataclass(frozen=True, kw_only=True)
class Problem:
    """How the API answers an exception: the status, the code a client switches on, and a fixed detail that never
    echoes the exception."""

    status: int
    code: ProblemCode
    detail: str
    headers: dict[str, str] = field(default_factory=dict)


class ProblemDetailsHandler:
    """Answers every error that leaves a route with an RFC 9457 problem details body.

    The exceptions of the table get the problem it gives; the HTTP errors of the framework, validation errors and
    unexpected errors take the same shape.
    """

    _MEDIA_TYPE: Final[str] = "application/problem+json"
    # The HTTP errors the framework raises: a missing access token, a parsing error, an unknown route
    _HTTP_ERROR_CODES: Final[dict[int, ProblemCode]] = {
        status.HTTP_400_BAD_REQUEST: ProblemCode.REQUEST_MALFORMED,
        status.HTTP_401_UNAUTHORIZED: ProblemCode.NOT_AUTHENTICATED,
        status.HTTP_404_NOT_FOUND: ProblemCode.NOT_FOUND,
        status.HTTP_405_METHOD_NOT_ALLOWED: ProblemCode.METHOD_NOT_ALLOWED,
    }

    def __init__(self, problems: dict[type[Exception], Problem]) -> None:
        self._problems = problems

    def register(self, app: FastAPI) -> None:
        for exc_class in self._problems:
            app.add_exception_handler(exc_class, self.handle_problem)

        app.add_exception_handler(StarletteHTTPException, self.handle_http_error)
        app.add_exception_handler(RequestValidationError, self.handle_validation_error)
        app.add_exception_handler(Exception, self.handle_unexpected_error)

    async def handle_problem(self, request: Request, exc: Exception) -> JSONResponse:
        # A subclass gets the problem of its closest mapped parent, as Starlette picked this handler
        problem = next(self._problems[cls] for cls in type(exc).__mro__ if cls in self._problems)

        headers = dict(problem.headers)
        if isinstance(exc, RetryLaterError):
            headers["Retry-After"] = format_datetime(exc.retry_at, usegmt=True)

        return self._respond(
            request,
            status_code=problem.status,
            code=problem.code,
            detail=problem.detail,
            headers=headers,
        )

    async def handle_http_error(self, request: Request, exc: Exception) -> JSONResponse:
        # Raised by the framework only: ours are exceptions of the table
        http_exc: StarletteHTTPException = exc  # type: ignore[assignment]
        return self._respond(
            request,
            status_code=http_exc.status_code,
            code=self._HTTP_ERROR_CODES.get(http_exc.status_code, ProblemCode.HTTP_ERROR),
            detail=str(http_exc.detail),
            headers=dict(http_exc.headers or {}),
        )

    async def handle_validation_error(self, request: Request, exc: Exception) -> JSONResponse:
        validation_exc: RequestValidationError = exc  # type: ignore[assignment]
        # Without the input: what was rejected may be a password, or a whole body holding one, and an answer ends up in
        # logs and browser tools. The location and the message say what to fix.
        # A parameter several dependencies read is validated by each of them: one error is enough. In one pass, as a
        # body with a long invalid list gives an error per item.
        errors: dict[tuple[object, ...], dict[str, Any]] = {}
        for error in validation_exc.errors():
            key = (tuple(error["loc"]), error["type"], error["msg"])
            errors.setdefault(key, {name: value for name, value in error.items() if name != "input"})

        return self._respond(
            request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ProblemCode.VALIDATION_ERROR,
            detail="The request is invalid",
            errors=jsonable_encoder(list(errors.values())),
        )

    async def handle_unexpected_error(self, request: Request, exc: Exception) -> JSONResponse:
        # The traceback stays in the logs: the client learns nothing of the internals
        logger.error(f"Unexpected error: {request.method} {request.url.path}", exc_info=exc)
        # Starlette answers it outside the middlewares, which never see this answer to add the ID to. Always set: the
        # request ID middleware wraps the routes of the app
        return self._respond(
            request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code=ProblemCode.UNEXPECTED,
            detail="An unexpected error occurred",
            headers={REQUEST_ID_HEADER: request_id_var.get()},
        )

    def _respond(
        self,
        request: Request,
        status_code: int,
        code: ProblemCode,
        detail: str,
        headers: dict[str, str] | None = None,
        errors: list[dict[str, object]] | None = None,
    ) -> JSONResponse:
        problem = ProblemDetails(
            title=HTTPStatus(status_code).phrase,
            status=status_code,
            detail=detail,
            instance=request.url.path,
            code=code,
            errors=errors,
        )
        return JSONResponse(
            content=problem.model_dump(exclude_none=True),
            status_code=status_code,
            headers=headers,
            media_type=self._MEDIA_TYPE,
        )


# The exceptions the routes let through: the domain's, those of the infrastructure a route calls, and the API's own
PROBLEMS: Final[dict[type[Exception], Problem]] = {
    AccessTokenExpiredError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        code=ProblemCode.ACCESS_TOKEN_EXPIRED,
        detail="Token has expired",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    AccessTokenInvalidError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        code=ProblemCode.ACCESS_TOKEN_INVALID,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    UserSessionEndedError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        code=ProblemCode.USER_SESSION_ENDED,
        detail="Session has ended",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    # The same answer as at the check of the access token: the logout only came a moment later
    UserSessionNotFoundError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        code=ProblemCode.USER_SESSION_ENDED,
        detail="Session has ended",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    PushNotConfiguredError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.PUSH_NOT_CONFIGURED,
        detail="Push is not configured on this server",
    ),
    PushEndpointRefusedError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.PUSH_ENDPOINT_REFUSED,
        detail="The endpoint is not at a push service this server knows",
    ),
    RedirectUriNotAllowedError: Problem(
        status=status.HTTP_400_BAD_REQUEST,
        code=ProblemCode.REDIRECT_URI_NOT_ALLOWED,
        detail="Redirect URI not allowed",
    ),
    TrackCursorInvalidError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.TRACK_CURSOR_INVALID,
        detail="The cursor is invalid: start again from the first page",
    ),
    RatingRangeInvalidError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.RATING_RANGE_INVALID,
        detail="The lowest rating cannot be above the highest",
    ),
    TierNotApplicableError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.TIER_NOT_APPLICABLE,
        detail="A tier applies to the genres only",
    ),
    ArtistFilterNotApplicableError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.ARTIST_FILTER_NOT_APPLICABLE,
        detail="The artist filter applies to the history tracks only",
    ),
    # Raised by the confirmation of a registration or a first login with Google, to the owner of the address: it
    # reveals nothing
    UserAlreadyExistsError: Problem(
        status=status.HTTP_409_CONFLICT, code=ProblemCode.EMAIL_TAKEN, detail="Email already registered"
    ),
    # Raised by the confirmation of an email change only, to the owner of the new address: it reveals nothing
    UserEmailAlreadyExistsError: Problem(
        status=status.HTTP_409_CONFLICT, code=ProblemCode.EMAIL_TAKEN, detail="Email already registered"
    ),
    UserEmailUnchangedError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.EMAIL_UNCHANGED,
        detail="This is already the email of the account",
    ),
    UserClientSettingsLimitError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.CLIENT_SETTINGS_LIMIT,
        detail="The account keeps no more client settings: remove some first",
    ),
    EmailTokenInvalidError: Problem(
        status=status.HTTP_400_BAD_REQUEST, code=ProblemCode.LINK_INVALID, detail="Invalid or expired link"
    ),
    UserInvalidCredentialsError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        code=ProblemCode.CREDENTIALS_INVALID,
        detail="Invalid credentials",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    GoogleLoginNotConfiguredError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.GOOGLE_LOGIN_NOT_CONFIGURED,
        detail="The login with Google is not configured on this server",
    ),
    IdentityCodeInvalidError: Problem(
        status=status.HTTP_400_BAD_REQUEST,
        code=ProblemCode.IDENTITY_CODE_INVALID,
        detail="Invalid or expired code: start the login again",
    ),
    UserIdentityEmailUntrustedError: Problem(
        status=status.HTTP_403_FORBIDDEN,
        code=ProblemCode.IDENTITY_EMAIL_UNTRUSTED,
        detail="Google does not host this address: register or log in by email",
    ),
    UserRegistrationNotAllowedError: Problem(
        status=status.HTTP_403_FORBIDDEN,
        code=ProblemCode.REGISTRATION_NOT_ALLOWED,
        detail="This address may not open an account",
    ),
    IdentityProviderUnavailableError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ProblemCode.IDENTITY_PROVIDER_UNAVAILABLE,
        detail="Google is unavailable: try again later",
    ),
    UserInactiveError: Problem(
        status=status.HTTP_403_FORBIDDEN, code=ProblemCode.ACCOUNT_INACTIVE, detail="User account is inactive"
    ),
    # Not a 401: the access token is valid, and a client would take a 401 for an ended session and log out
    UserPasswordInvalidError: Problem(
        status=status.HTTP_403_FORBIDDEN, code=ProblemCode.PASSWORD_WRONG, detail="Current password is wrong"
    ),
    # One answer for every refused refresh: which token was a copy is no business of whoever sent it
    UserSessionInvalidError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        code=ProblemCode.REFRESH_TOKEN_INVALID,
        detail="Invalid refresh token: log in again",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    # Neither the limit nor what it counts: the client only learns when to try again
    TooManyAttemptsError: Problem(
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        code=ProblemCode.TOO_MANY_ATTEMPTS,
        detail="Too many attempts: try again after the date in Retry-After",
    ),
    # Nothing to retry on its own: the user asks again, a new link replacing the one not sent
    EmailSendError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ProblemCode.EMAIL_UNAVAILABLE,
        detail="The email could not be sent: try again later",
    ),
    # The authentication fails closed: unlimited attempts while Redis is down would open it to guessing
    RateLimiterUnavailableError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ProblemCode.AUTHENTICATION_UNAVAILABLE,
        detail="Authentication is unavailable: try again later",
    ),
    ProviderOAuthStateInvalidError: Problem(
        status=status.HTTP_400_BAD_REQUEST, code=ProblemCode.OAUTH_STATE_INVALID, detail="Invalid or expired state"
    ),
    # The adapter logs why the provider refused the code
    ProviderExchangeCodeError: Problem(
        status=status.HTTP_400_BAD_REQUEST,
        code=ProblemCode.OAUTH_CODE_EXCHANGE_FAILED,
        detail="Failed to exchange code",
    ),
    ProviderAuthTokenNotFoundError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.PROVIDER_NOT_CONNECTED,
        detail="The provider is not connected: connect it first",
    ),
    # The provider asked for a longer wait than its adapter accepts
    ProviderRateLimitExceededError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ProblemCode.PROVIDER_BUSY,
        detail="The provider is busy: try again later, nothing was changed",
    ),
    ProviderRequestError: Problem(
        status=status.HTTP_502_BAD_GATEWAY,
        code=ProblemCode.PROVIDER_FAILED,
        detail="The provider failed: nothing was changed",
    ),
    ProviderNoActiveDeviceError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.PROVIDER_NO_ACTIVE_DEVICE,
        detail="No active device: start a track in the provider's app, then try again",
    ),
    ProviderPremiumRequiredError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.PROVIDER_PREMIUM_REQUIRED,
        detail="The provider plays on a device for its Premium accounts only",
    ),
    ProviderPlaybackRefusedError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.PROVIDER_PLAYBACK_REFUSED,
        detail="The provider refused the playback command",
    ),
    # Never an amount: the backend logs the figures
    LLMBudgetExceededError: Problem(
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        code=ProblemCode.LLM_BUDGET_EXCEEDED,
        detail="The LLM quota of the period is used up: try again after the date in Retry-After",
    ),
    JobNotFoundError: Problem(
        status=status.HTTP_404_NOT_FOUND, code=ProblemCode.JOB_NOT_FOUND, detail="Job not found"
    ),
    JobAlreadyActiveError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.JOB_ALREADY_ACTIVE,
        detail="A job of this kind is already pending or running",
    ),
    TasteProfileNotFoundError: Problem(
        status=status.HTTP_404_NOT_FOUND, code=ProblemCode.TASTE_PROFILE_NOT_FOUND, detail="Taste profile not found"
    ),
    PlaylistNotFoundError: Problem(
        status=status.HTTP_404_NOT_FOUND, code=ProblemCode.PLAYLIST_NOT_FOUND, detail="Playlist not found"
    ),
    PlaylistVerdictNotApplicableError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.PLAYLIST_VERDICT_NOT_APPLICABLE,
        detail="A history playlist takes no verdict: only a discovery or an exploration does",
    ),
    TrackNotFoundError: Problem(
        status=status.HTTP_404_NOT_FOUND, code=ProblemCode.TRACK_NOT_FOUND, detail="Track not found"
    ),
    TrackNotLinkedError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.TRACK_NOT_LINKED,
        detail="The track is not linked to this provider",
    ),
    BlacklistItemNotFoundError: Problem(
        status=status.HTTP_404_NOT_FOUND,
        code=ProblemCode.BLACKLIST_ENTRY_NOT_FOUND,
        detail="Blacklist entry not found",
    ),
    TasteProfileBuildInProgressError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.TASTE_BUILD_IN_PROGRESS,
        detail="A build of this taste profile is running",
    ),
    TasteProfileAlreadyExistsError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.TASTE_PROFILE_ALREADY_EXISTS,
        detail="This taste profile is already built: delete it to build it again",
    ),
    TasteProfileStatusNotReadyError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.TASTE_PROFILE_NOT_READY,
        detail="This taste profile is still building: wait for its build to finish",
    ),
    TasteProfileRatedOnlyMismatchError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.TASTE_PROFILE_RATED_ONLY_MISMATCH,
        detail="This taste profile was started with another rated_only: send the same to resume it, or delete it",
    ),
    # The checks of a job before it is queued: it would fail in the worker
    TasteProfileNoSeedError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.TASTE_NO_SEED,
        detail="No played track to build from: import a streaming history first, or rate tracks with rated_only",
    ),
    TrackLibraryEmptyError: Problem(
        status=status.HTTP_409_CONFLICT,
        code=ProblemCode.TRACK_LIBRARY_EMPTY,
        detail="No track yet: import a streaming history first",
    ),
    # The checks of an upload, before it is stored
    ArchiveInvalidError: Problem(
        status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        code=ProblemCode.ARCHIVE_INVALID,
        detail="The file is not a readable zip archive",
    ),
    ArchiveTooLargeError: Problem(
        status=status.HTTP_413_CONTENT_TOO_LARGE, code=ProblemCode.ARCHIVE_TOO_LARGE, detail="The archive is too large"
    ),
    ArchiveEmptyError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.ARCHIVE_EMPTY,
        detail="The archive holds no file",
    ),
    StreamingHistoryFilesNotFoundError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ProblemCode.HISTORY_FILES_NOT_FOUND,
        detail="The archive holds no streaming history file",
    ),
    # The upload itself is fine: its storage failed
    FileStorageUnavailableError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ProblemCode.STORAGE_UNAVAILABLE,
        detail="The file could not be stored: try again later, nothing was changed",
    ),
}
