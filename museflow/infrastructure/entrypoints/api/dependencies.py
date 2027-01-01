import ipaddress
import logging
from collections.abc import AsyncGenerator
from typing import Annotated
from typing import Final

from fastapi import Depends
from fastapi import Query
from fastapi import Request
from fastapi import Response
from fastapi.security import OAuth2PasswordBearer

from pydantic import AnyUrl

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

import jwt

from museflow.application.outputs.security import AccessTokenClaims
from museflow.application.ports.archive import ArchivePort
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.identity import IdentityProviderPort
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.providers.catalog import ProviderCatalogPort
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.providers.oauth import ProviderOAuthPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.security import StateTokenGeneratorPort
from museflow.application.ports.storage import FileStoragePort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import RateLimitScope
from museflow.domain.exceptions import TooManyAttemptsError
from museflow.domain.exceptions import UserInactiveError
from museflow.domain.types import LLMBudgetAmounts
from museflow.domain.types import RateLimits
from museflow.infrastructure.entrypoints.api.const import API_V1_PREFIX
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_DEFAULT
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_MAX
from museflow.infrastructure.entrypoints.api.const import STATS_CONFIDENCE_MAX
from museflow.infrastructure.entrypoints.api.exceptions import AccessTokenExpiredError
from museflow.infrastructure.entrypoints.api.exceptions import AccessTokenInvalidError
from museflow.infrastructure.entrypoints.api.exceptions import GoogleLoginNotConfiguredError
from museflow.infrastructure.entrypoints.api.exceptions import PushNotConfiguredError
from museflow.infrastructure.entrypoints.api.exceptions import RedirectUriNotAllowedError
from museflow.infrastructure.entrypoints.api.exceptions import UserSessionEndedError
from museflow.infrastructure.entrypoints.api.schemas import PageParams
from museflow.infrastructure.entrypoints.wiring import Wiring
from museflow.infrastructure.settings.app import app_settings
from museflow.infrastructure.settings.spotify import spotify_settings
from museflow.infrastructure.settings.web_push import web_push_settings

logger = logging.getLogger(__name__)

oauth2_scheme: Final[OAuth2PasswordBearer] = OAuth2PasswordBearer(tokenUrl=f"{API_V1_PREFIX}/users/login")


def get_wiring(request: Request) -> Wiring:
    # Opened by the lifespan, for the process.
    wiring: Wiring = request.app.state.wiring
    return wiring


def get_session_factory(wiring: Annotated[Wiring, Depends(get_wiring)]) -> async_sessionmaker[AsyncSession]:
    return wiring.session_factory


def get_unit_of_work(wiring: Annotated[Wiring, Depends(get_wiring)]) -> UnitOfWorkPort:
    # FastAPI caches it for the request, whose steps run one after another.
    return wiring.build_unit_of_work()


def get_password_hasher(wiring: Annotated[Wiring, Depends(get_wiring)]) -> PasswordHasherPort:
    return wiring.build_password_hasher()


def get_access_token_manager(wiring: Annotated[Wiring, Depends(get_wiring)]) -> AccessTokenManagerPort:
    return wiring.build_access_token_manager()


def get_refresh_token_manager(wiring: Annotated[Wiring, Depends(get_wiring)]) -> RefreshTokenManagerPort:
    return wiring.build_refresh_token_manager()


def get_email_token_manager(wiring: Annotated[Wiring, Depends(get_wiring)]) -> EmailTokenManagerPort:
    return wiring.build_email_token_manager()


def get_identity_provider(wiring: Annotated[Wiring, Depends(get_wiring)]) -> IdentityProviderPort:
    identity_provider = wiring.build_identity_provider()
    if identity_provider is None:
        raise GoogleLoginNotConfiguredError()

    return identity_provider


def get_user_notifier(wiring: Annotated[Wiring, Depends(get_wiring)]) -> UserNotifierPort:
    return wiring.build_user_notifier()


def get_state_token_generator(wiring: Annotated[Wiring, Depends(get_wiring)]) -> StateTokenGeneratorPort:
    return wiring.build_state_token_generator()


def get_file_storage(wiring: Annotated[Wiring, Depends(get_wiring)]) -> FileStoragePort:
    return wiring.build_file_storage()


def get_archive_reader(wiring: Annotated[Wiring, Depends(get_wiring)]) -> ArchivePort:
    return wiring.build_archive_reader()


def get_default_llm_budgets() -> LLMBudgetAmounts:
    return app_settings.LLM_BUDGETS


def get_registration_allowed_emails() -> frozenset[str] | None:
    return app_settings.REGISTRATION_ALLOWED_EMAILS


def get_vapid_public_key() -> str:
    # Derived at each read
    public_key = web_push_settings.vapid_public_key
    if public_key is None:
        raise PushNotConfiguredError()

    return public_key


def get_push_endpoint_origins() -> list[str]:
    return web_push_settings.ENDPOINT_ORIGINS


def get_stats_confidence(
    confidence: Annotated[
        int | None,
        Query(
            ge=0,
            le=STATS_CONFIDENCE_MAX,
            description=(
                "How many rated tracks a group needs before its own average counts more than the library's: the "
                "smaller groups are pulled toward the library's average. Null takes the server's setting"
            ),
        ),
    ] = None,
) -> int:
    # The default is a setting, tuned per deployment: the contract publishes no number that would then lie
    return confidence if confidence is not None else app_settings.STATS_BAYESIAN_CONFIDENCE


def get_rate_limiter(wiring: Annotated[Wiring, Depends(get_wiring)]) -> RateLimiterPort:
    return wiring.build_rate_limiter()


def get_auth_rate_limits() -> RateLimits:
    return {
        RateLimitScope.LOGIN_EMAIL_IP: app_settings.RATE_LIMIT_LOGIN_EMAIL_IP,
        RateLimitScope.LOGIN_EMAIL: app_settings.RATE_LIMIT_LOGIN_EMAIL,
        RateLimitScope.LOGIN_IP: app_settings.RATE_LIMIT_LOGIN_IP,
        RateLimitScope.LOGIN_GOOGLE_IP: app_settings.RATE_LIMIT_LOGIN_GOOGLE_IP,
        RateLimitScope.EMAIL_IP: app_settings.RATE_LIMIT_EMAIL_IP,
        RateLimitScope.EMAIL_RECIPIENT: app_settings.RATE_LIMIT_EMAIL_RECIPIENT,
        RateLimitScope.ACCOUNT_CHANGE_USER: app_settings.RATE_LIMIT_ACCOUNT_CHANGE_USER,
    }


def get_client_ip(request: Request) -> str:
    """The address of the client, as the rate limits count it.

    uvicorn reads it from the `X-Forwarded-For` the proxy sets. An IPv6 address counts by its /64 network: a provider
    hands a whole /64 to each subscriber, who could take a new address, so a new budget, for every attempt.
    """
    # No client: a transport that gives no address. They share one budget, rather than none.
    host = request.client.host if request.client else "unknown"

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host

    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, 64), strict=False))
    return str(address)


async def check_email_rate_limit(
    client_ip: Annotated[str, Depends(get_client_ip)],
    limits: Annotated[RateLimits, Depends(get_auth_rate_limits)],
    rate_limiter: Annotated[RateLimiterPort, Depends(get_rate_limiter)],
) -> None:
    """Counts every request from the address to a route that emails a typed address (registration, password reset,
    email change), refused ones included: each one sends an email.

    A guard of the route rather than a step of the use case: the client's address is the request's, which the
    application never sees. The limit per recipient, which the application sees, is its own.

    Raises:
        TooManyAttemptsError: If the address asked too many emails lately.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the request is refused rather than unlimited.
    """
    scope = RateLimitScope.EMAIL_IP
    retry_at = await rate_limiter.hit(scope, client_ip, limits[scope])

    if retry_at is not None:
        # Not the address: a log never holds it in clear
        logger.warning(f"Email request refused by its client rate limit until {retry_at.isoformat()}")
        raise TooManyAttemptsError("Too many emails asked", retry_at=retry_at)


async def check_google_login_rate_limit(
    client_ip: Annotated[str, Depends(get_client_ip)],
    limits: Annotated[RateLimits, Depends(get_auth_rate_limits)],
    rate_limiter: Annotated[RateLimiterPort, Depends(get_rate_limiter)],
) -> None:
    """Counts every login with Google from the address, the successful ones included: each one calls Google.

    Raises:
        TooManyAttemptsError: If the address tried too many of them lately.
        RateLimiterUnavailableError: If the rate limiter cannot answer: the login is refused rather than unlimited.
    """
    scope = RateLimitScope.LOGIN_GOOGLE_IP
    retry_at = await rate_limiter.hit(scope, client_ip, limits[scope])

    if retry_at is not None:
        # Not the address: a log never holds it in clear
        logger.warning(f"Google login refused by its client rate limit until {retry_at.isoformat()}")
        raise TooManyAttemptsError("Too many logins with Google", retry_at=retry_at)


def forbid_caching(response: Response) -> None:
    """For an answer that holds tokens: no cache (a browser, a proxy) may keep it (RFC 6749, section 5.1)."""
    response.headers["Cache-Control"] = "no-store"


def get_page_params(
    limit: Annotated[
        int, Query(ge=1, le=PAGE_LIMIT_MAX, description="How many items the page holds")
    ] = PAGE_LIMIT_DEFAULT,
    offset: Annotated[int, Query(ge=0, description="How many items to skip, from the start of the collection")] = 0,
) -> PageParams:
    return PageParams(limit=limit, offset=offset)


def get_redirect_uri(
    provider: MusicProvider,
    redirect_uri: Annotated[
        AnyUrl, Query(description="Where the provider sends the browser back: the client's page or app")
    ],
) -> AnyUrl:
    # Only the clients registered with the provider: any other URI would send the code to someone else.
    match provider:
        case MusicProvider.SPOTIFY:
            allowed_uris = spotify_settings.REDIRECT_URIS
        case _:
            raise ValueError(f"Unknown provider: {provider}")

    if str(redirect_uri) not in {str(uri) for uri in allowed_uris}:
        raise RedirectUriNotAllowedError()

    return redirect_uri


async def get_provider_oauth(
    provider: MusicProvider,
    redirect_uri: Annotated[AnyUrl, Depends(get_redirect_uri)],
    wiring: Annotated[Wiring, Depends(get_wiring)],
) -> AsyncGenerator[ProviderOAuthPort]:
    async with wiring.build_provider_oauth(provider, redirect_uri) as provider_oauth:
        yield provider_oauth


def get_job_progress_cache(wiring: Annotated[Wiring, Depends(get_wiring)]) -> JobProgressCachePort:
    return wiring.build_job_progress_cache()


def get_album_cover_cache(wiring: Annotated[Wiring, Depends(get_wiring)]) -> AlbumCoverCachePort:
    return wiring.build_album_cover_cache()


async def get_provider_catalog(
    provider: MusicProvider,
    wiring: Annotated[Wiring, Depends(get_wiring)],
) -> AsyncGenerator[ProviderCatalogPort]:
    async with wiring.build_provider_catalog(provider) as provider_catalog:
        yield provider_catalog


def get_access_token_claims(
    token: Annotated[str, Depends(oauth2_scheme)],
    access_token_manager: Annotated[AccessTokenManagerPort, Depends(get_access_token_manager)],
) -> AccessTokenClaims:
    try:
        return access_token_manager.decode(token)
    except jwt.ExpiredSignatureError as exc:
        raise AccessTokenExpiredError() from exc
    except jwt.InvalidTokenError as exc:
        logger.debug("Invalid token")
        raise AccessTokenInvalidError() from exc


async def get_current_user(
    claims: Annotated[AccessTokenClaims, Depends(get_access_token_claims)],
    uow: Annotated[UnitOfWorkPort, Depends(get_unit_of_work)],
) -> User:
    """The user of the access token, if its session is still live: a logout ends it at the next request, not at its
    `exp`."""
    async with uow:
        user = await uow.user_sessions.get_user(claims.session_id, user_id=claims.user_id)

    # A deleted user's sessions went with it
    if user is None:
        logger.debug("Session has ended", extra={"session_id": str(claims.session_id)})
        raise UserSessionEndedError()
    if not user.is_active:
        logger.debug("Inactive user", extra={"user_id": str(user.id)})
        raise UserInactiveError()

    return user


async def get_interactive_provider_library(
    provider: Annotated[MusicProvider, Query(description="The provider the command is sent to")],
    current_user: Annotated[User, Depends(get_current_user)],
    uow: Annotated[UnitOfWorkPort, Depends(get_unit_of_work)],
    wiring: Annotated[Wiring, Depends(get_wiring)],
) -> AsyncGenerator[ProviderLibraryPort]:
    """The user's library at the provider, for a route whose caller waits: its calls fail soon."""
    async with wiring.build_provider_library(
        provider, user=current_user, uow=uow, interactive=True
    ) as provider_library:
        yield provider_library


# What several routes take: the dependency rides on the type.
WiringDep = Annotated[Wiring, Depends(get_wiring)]
UnitOfWorkDep = Annotated[UnitOfWorkPort, Depends(get_unit_of_work)]
PasswordHasherDep = Annotated[PasswordHasherPort, Depends(get_password_hasher)]
AccessTokenManagerDep = Annotated[AccessTokenManagerPort, Depends(get_access_token_manager)]
RefreshTokenManagerDep = Annotated[RefreshTokenManagerPort, Depends(get_refresh_token_manager)]
EmailTokenManagerDep = Annotated[EmailTokenManagerPort, Depends(get_email_token_manager)]
IdentityProviderDep = Annotated[IdentityProviderPort, Depends(get_identity_provider)]
UserNotifierDep = Annotated[UserNotifierPort, Depends(get_user_notifier)]
ProviderOAuthDep = Annotated[ProviderOAuthPort, Depends(get_provider_oauth)]
ProviderCatalogDep = Annotated[ProviderCatalogPort, Depends(get_provider_catalog)]
JobProgressCacheDep = Annotated[JobProgressCachePort, Depends(get_job_progress_cache)]
AlbumCoverCacheDep = Annotated[AlbumCoverCachePort, Depends(get_album_cover_cache)]
FileStorageDep = Annotated[FileStoragePort, Depends(get_file_storage)]
ArchiveReaderDep = Annotated[ArchivePort, Depends(get_archive_reader)]
PageParamsDep = Annotated[PageParams, Depends(get_page_params)]
DefaultLLMBudgetsDep = Annotated[LLMBudgetAmounts, Depends(get_default_llm_budgets)]
RegistrationAllowedEmailsDep = Annotated[frozenset[str] | None, Depends(get_registration_allowed_emails)]
VapidPublicKeyDep = Annotated[str, Depends(get_vapid_public_key)]
PushEndpointOriginsDep = Annotated[list[str], Depends(get_push_endpoint_origins)]
StatsConfidenceDep = Annotated[int, Depends(get_stats_confidence)]
RateLimiterDep = Annotated[RateLimiterPort, Depends(get_rate_limiter)]
AuthRateLimitsDep = Annotated[RateLimits, Depends(get_auth_rate_limits)]
ClientIpDep = Annotated[str, Depends(get_client_ip)]
AccessTokenClaimsDep = Annotated[AccessTokenClaims, Depends(get_access_token_claims)]
CurrentUserDep = Annotated[User, Depends(get_current_user)]
InteractiveProviderLibraryDep = Annotated[ProviderLibraryPort, Depends(get_interactive_provider_library)]
