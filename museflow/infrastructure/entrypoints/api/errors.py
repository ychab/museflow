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
from museflow.domain.exceptions import JobAlreadyActiveError
from museflow.domain.exceptions import JobNotFoundError
from museflow.domain.exceptions import LLMBudgetExceededError
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.domain.exceptions import ProviderExchangeCodeError
from museflow.domain.exceptions import ProviderOAuthStateInvalidError
from museflow.domain.exceptions import ProviderRateLimitExceededError
from museflow.domain.exceptions import ProviderRequestError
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
from museflow.domain.exceptions import UserAlreadyExistsError
from museflow.domain.exceptions import UserEmailAlreadyExistsError
from museflow.domain.exceptions import UserEmailUnchangedError
from museflow.domain.exceptions import UserInactiveError
from museflow.domain.exceptions import UserInvalidCredentialsError
from museflow.domain.exceptions import UserPasswordInvalidError
from museflow.domain.exceptions import UserSessionInvalidError
from museflow.infrastructure.config.loggers.context import request_id_var
from museflow.infrastructure.entrypoints.api.const import REQUEST_ID_HEADER
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class Problem:
    """How the API answers a domain exception: the status, and a fixed detail that never echoes the exception."""

    status: int
    detail: str
    headers: dict[str, str] = field(default_factory=dict)


class ProblemDetailsHandler:
    """Answers every error that leaves a route with an RFC 9457 problem details body.

    The domain exceptions get the problem their table gives; HTTP errors (the dependencies' 401, Starlette's 404),
    validation errors and unexpected errors take the same shape.
    """

    _MEDIA_TYPE: Final[str] = "application/problem+json"

    def __init__(self, problems: dict[type[Exception], Problem]) -> None:
        self._problems = problems

    def register(self, app: FastAPI) -> None:
        for exc_class in self._problems:
            app.add_exception_handler(exc_class, self.handle_domain_error)

        app.add_exception_handler(StarletteHTTPException, self.handle_http_error)
        app.add_exception_handler(RequestValidationError, self.handle_validation_error)
        app.add_exception_handler(Exception, self.handle_unexpected_error)

    async def handle_domain_error(self, request: Request, exc: Exception) -> JSONResponse:
        # A subclass gets the problem of its closest mapped parent, as Starlette picked this handler
        problem = next(self._problems[cls] for cls in type(exc).__mro__ if cls in self._problems)

        headers = dict(problem.headers)
        if isinstance(exc, RetryLaterError):
            headers["Retry-After"] = format_datetime(exc.retry_at, usegmt=True)

        return self._respond(request, status_code=problem.status, detail=problem.detail, headers=headers)

    async def handle_http_error(self, request: Request, exc: Exception) -> JSONResponse:
        # Raised by the dependencies (authentication, redirect URI) and by Starlette (404, 405)
        http_exc: StarletteHTTPException = exc  # type: ignore[assignment]
        return self._respond(
            request,
            status_code=http_exc.status_code,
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
            detail="An unexpected error occurred",
            headers={REQUEST_ID_HEADER: request_id_var.get()},
        )

    def _respond(
        self,
        request: Request,
        status_code: int,
        detail: str,
        headers: dict[str, str] | None = None,
        errors: list[dict[str, object]] | None = None,
    ) -> JSONResponse:
        problem = ProblemDetails(
            title=HTTPStatus(status_code).phrase,
            status=status_code,
            detail=detail,
            instance=request.url.path,
            errors=errors,
        )
        return JSONResponse(
            content=problem.model_dump(exclude_none=True),
            status_code=status_code,
            headers=headers,
            media_type=self._MEDIA_TYPE,
        )


# The exceptions the routes let through: the domain's, and those of the infrastructure a route calls
PROBLEMS: Final[dict[type[Exception], Problem]] = {
    # Raised by the confirmation of a registration only, to the owner of the address: it reveals nothing
    UserAlreadyExistsError: Problem(status=status.HTTP_409_CONFLICT, detail="Email already registered"),
    # Raised by the confirmation of an email change only, to the owner of the new address: it reveals nothing
    UserEmailAlreadyExistsError: Problem(status=status.HTTP_409_CONFLICT, detail="Email already registered"),
    UserEmailUnchangedError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="This is already the email of the account",
    ),
    EmailTokenInvalidError: Problem(status=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired link"),
    UserInvalidCredentialsError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    UserInactiveError: Problem(status=status.HTTP_403_FORBIDDEN, detail="User account is inactive"),
    # Not a 401: the access token is valid, and a client would take a 401 for an ended session and log out
    UserPasswordInvalidError: Problem(status=status.HTTP_403_FORBIDDEN, detail="Current password is wrong"),
    # One answer for every refused refresh: which token was a copy is no business of whoever sent it
    UserSessionInvalidError: Problem(
        status=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid refresh token: log in again",
        headers={"WWW-Authenticate": "Bearer"},
    ),
    # Neither the limit nor what it counts: the client only learns when to try again
    TooManyAttemptsError: Problem(
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many attempts: try again after the date in Retry-After",
    ),
    # Nothing to retry on its own: the user asks again, a new link replacing the one not sent
    EmailSendError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="The email could not be sent: try again later",
    ),
    # The authentication fails closed: unlimited attempts while Redis is down would open it to guessing
    RateLimiterUnavailableError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Authentication is unavailable: try again later",
    ),
    ProviderOAuthStateInvalidError: Problem(status=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired state"),
    # The adapter logs why the provider refused the code
    ProviderExchangeCodeError: Problem(status=status.HTTP_400_BAD_REQUEST, detail="Failed to exchange code"),
    ProviderAuthTokenNotFoundError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="The provider is not connected: connect it first",
    ),
    # The provider asked for a longer wait than its adapter accepts
    ProviderRateLimitExceededError: Problem(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="The provider is busy: try again later, nothing was changed",
    ),
    ProviderRequestError: Problem(
        status=status.HTTP_502_BAD_GATEWAY, detail="The provider failed: nothing was changed"
    ),
    # Never an amount: the backend logs the figures
    LLMBudgetExceededError: Problem(
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="The LLM quota of the period is used up: try again after the date in Retry-After",
    ),
    JobNotFoundError: Problem(status=status.HTTP_404_NOT_FOUND, detail="Job not found"),
    JobAlreadyActiveError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="A job of this kind is already pending or running",
    ),
    TasteProfileNotFoundError: Problem(status=status.HTTP_404_NOT_FOUND, detail="Taste profile not found"),
    PlaylistNotFoundError: Problem(status=status.HTTP_404_NOT_FOUND, detail="Playlist not found"),
    TrackNotFoundError: Problem(status=status.HTTP_404_NOT_FOUND, detail="Track not found"),
    BlacklistItemNotFoundError: Problem(status=status.HTTP_404_NOT_FOUND, detail="Blacklist entry not found"),
    TasteProfileBuildInProgressError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="A build of this taste profile is running",
    ),
    TasteProfileAlreadyExistsError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="This taste profile is already built: delete it to build it again",
    ),
    TasteProfileStatusNotReadyError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="This taste profile is still building: wait for its build to finish",
    ),
    TasteProfileRatedOnlyMismatchError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="This taste profile was started with another rated_only: send the same to resume it, or delete it",
    ),
    # The checks of a job before it is queued: it would fail in the worker
    TasteProfileNoSeedError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="No played track to build from: import a streaming history first, or rate tracks with rated_only",
    ),
    TrackLibraryEmptyError: Problem(
        status=status.HTTP_409_CONFLICT,
        detail="No track yet: import a streaming history first",
    ),
    # The checks of an upload, before it is stored
    ArchiveInvalidError: Problem(
        status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail="The file is not a readable zip archive",
    ),
    ArchiveTooLargeError: Problem(status=status.HTTP_413_CONTENT_TOO_LARGE, detail="The archive is too large"),
    ArchiveEmptyError: Problem(status=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The archive holds no file"),
    StreamingHistoryFilesNotFoundError: Problem(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="The archive holds no streaming history file",
    ),
}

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
