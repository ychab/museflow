from collections.abc import AsyncGenerator
from datetime import timedelta
from unittest import mock

from pydantic import HttpUrl

import pytest

from museflow.application.inputs.history import StreamingHistoryFileStats
from museflow.application.ports.advisor import AdvisorPort
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.enricher import TrackEnricherPort
from museflow.application.ports.identity import IdentityProviderPort
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.progress import ProgressPort
from museflow.application.ports.providers.history import ProviderStreamingHistoryPort
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.repositories.auth import OAuthProviderStateRepository
from museflow.application.ports.repositories.auth import OAuthProviderTokenRepository
from museflow.application.ports.repositories.blacklist import BlacklistRepository
from museflow.application.ports.repositories.job import JobRepository
from museflow.application.ports.repositories.llm import LLMBudgetRepository
from museflow.application.ports.repositories.llm import LLMUsageRepository
from museflow.application.ports.repositories.playlist import PlaylistRepository
from museflow.application.ports.repositories.taste import TasteProfileRepository
from museflow.application.ports.repositories.taste_build import TasteProfileBuildRepository
from museflow.application.ports.repositories.track import TrackRepository
from museflow.application.ports.repositories.track_play import TrackPlayRepository
from museflow.application.ports.repositories.track_skip import TrackSkipRepository
from museflow.application.ports.repositories.users import EmailTokenRepository
from museflow.application.ports.repositories.users import UserIdentityRepository
from museflow.application.ports.repositories.users import UserPushSubscriptionRepository
from museflow.application.ports.repositories.users import UserRepository
from museflow.application.ports.repositories.users import UserSessionRepository
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.security import StateTokenGeneratorPort
from museflow.application.ports.storage import FileStoragePort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.auth import OAuthProviderState
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import ReasoningEffort
from museflow.domain.value_objects.auth import OAuthProviderTokenPayload
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.domain.value_objects.rate_limit import RateLimitSlot
from museflow.domain.value_objects.taste import DiscoveryArtistStrategy
from museflow.infrastructure.adapters.advisors.openrouter.client import OpenRouterAdvisorAdapter
from museflow.infrastructure.adapters.common.llm.client import OpenRouterClient
from museflow.infrastructure.adapters.enrichers.openrouter.client import OpenRouterTrackEnricherAdapter
from museflow.infrastructure.adapters.profilers.openrouter.client import OpenRouterTasteProfileAdapter
from museflow.infrastructure.adapters.providers.spotify.library import SpotifyLibraryAdapter
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.session import SpotifyOAuthSessionClient
from museflow.infrastructure.settings.openrouter import LLMSettings

from tests.unit.factories.entities.auth import OAuthProviderStateFactory
from tests.unit.factories.entities.auth import OAuthProviderUserTokenFactory
from tests.unit.factories.entities.taste import TasteProfileFactory
from tests.unit.factories.entities.user import UserFactory
from tests.unit.factories.value_objects.auth import OAuthProviderTokenPayloadFactory
from tests.unit.factories.value_objects.discovery import DiscoveryArtistStrategyFactory

# --- Security Mocks ---


@pytest.fixture
def mock_password_hasher() -> mock.AsyncMock:
    return mock.AsyncMock(spec=PasswordHasherPort)


@pytest.fixture
def mock_rate_limiter() -> mock.AsyncMock:
    """A rate limiter that allows every hit and reserves a slot starting now, unless the test says otherwise."""
    rate_limiter = mock.AsyncMock(spec=RateLimiterPort)
    rate_limiter.hit.return_value = None
    rate_limiter.hit_all.return_value = None
    rate_limiter.reserve.return_value = RateLimitSlot(wait=timedelta(0), reserved=True)
    return rate_limiter


@pytest.fixture
def mock_access_token_manager() -> mock.Mock:
    return mock.Mock(spec=AccessTokenManagerPort)


@pytest.fixture
def mock_refresh_token_manager() -> mock.Mock:
    return mock.Mock(spec=RefreshTokenManagerPort, lifetime=timedelta(days=30))


@pytest.fixture
def mock_email_token_manager() -> mock.Mock:
    email_token_manager = mock.Mock(spec=EmailTokenManagerPort)
    email_token_manager.lifetime.return_value = timedelta(hours=24)
    return email_token_manager


@pytest.fixture
def mock_user_notifier() -> mock.AsyncMock:
    return mock.AsyncMock(spec=UserNotifierPort)


@pytest.fixture
def mock_push_sender() -> mock.AsyncMock:
    return mock.AsyncMock(spec=PushNotificationSenderPort)


@pytest.fixture
def mock_identity_provider() -> mock.AsyncMock:
    return mock.AsyncMock(spec=IdentityProviderPort)


@pytest.fixture
def mock_state_token_generator() -> mock.Mock:
    return mock.Mock(spec=StateTokenGeneratorPort)


# --- Repository Mocks ---


@pytest.fixture
def mock_user_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=UserRepository)


@pytest.fixture
def mock_user_identity_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=UserIdentityRepository)


@pytest.fixture
def mock_user_session_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=UserSessionRepository)


@pytest.fixture
def mock_user_push_subscription_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=UserPushSubscriptionRepository)


@pytest.fixture
def mock_email_token_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=EmailTokenRepository)


@pytest.fixture
def mock_auth_state_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=OAuthProviderStateRepository)


@pytest.fixture
def mock_auth_token_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=OAuthProviderTokenRepository)


@pytest.fixture
def mock_track_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=TrackRepository)


@pytest.fixture
def mock_track_play_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=TrackPlayRepository)


@pytest.fixture
def mock_track_skip_repository() -> mock.AsyncMock:
    repository = mock.AsyncMock(spec=TrackSkipRepository)
    # No rejected track unless a test says so: discovery reads them on every run
    repository.get_rejections.return_value = []
    return repository


@pytest.fixture
def mock_taste_profile_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=TasteProfileRepository)


@pytest.fixture
def mock_taste_build_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=TasteProfileBuildRepository)


@pytest.fixture
def mock_blacklist_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=BlacklistRepository)


@pytest.fixture
def mock_playlist_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=PlaylistRepository)


@pytest.fixture
def mock_llm_usage_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=LLMUsageRepository)


@pytest.fixture
def mock_llm_budget_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=LLMBudgetRepository)


@pytest.fixture
def mock_job_repository() -> mock.AsyncMock:
    return mock.AsyncMock(spec=JobRepository)


@pytest.fixture
def mock_uow(
    mock_user_repository: mock.AsyncMock,
    mock_user_identity_repository: mock.AsyncMock,
    mock_user_session_repository: mock.AsyncMock,
    mock_user_push_subscription_repository: mock.AsyncMock,
    mock_email_token_repository: mock.AsyncMock,
    mock_auth_state_repository: mock.AsyncMock,
    mock_auth_token_repository: mock.AsyncMock,
    mock_track_repository: mock.AsyncMock,
    mock_track_play_repository: mock.AsyncMock,
    mock_track_skip_repository: mock.AsyncMock,
    mock_taste_profile_repository: mock.AsyncMock,
    mock_taste_build_repository: mock.AsyncMock,
    mock_blacklist_repository: mock.AsyncMock,
    mock_playlist_repository: mock.AsyncMock,
    mock_llm_usage_repository: mock.AsyncMock,
    mock_llm_budget_repository: mock.AsyncMock,
    mock_job_repository: mock.AsyncMock,
) -> mock.AsyncMock:
    """Unit of work whose repositories are the repository mocks above, so tests configure those directly.

    `block_open` tells whether a block is open, so a test can check that a remote call runs outside any block.
    """
    uow = mock.AsyncMock(spec=UnitOfWorkPort)
    uow.block_open = False

    async def enter() -> mock.AsyncMock:
        if uow.block_open:
            raise RuntimeError("A unit of work block is already open")
        uow.block_open = True
        return uow

    async def exit_(*exc_info: object) -> None:
        # Returning None (not a truthy mock) lets the exceptions raised in the block propagate.
        uow.block_open = False

    uow.__aenter__.side_effect = enter
    uow.__aexit__.side_effect = exit_

    uow.users = mock_user_repository
    uow.user_identities = mock_user_identity_repository
    uow.user_sessions = mock_user_session_repository
    uow.user_push_subscriptions = mock_user_push_subscription_repository
    uow.email_tokens = mock_email_token_repository
    uow.auth_states = mock_auth_state_repository
    uow.auth_tokens = mock_auth_token_repository
    uow.tracks = mock_track_repository
    uow.track_plays = mock_track_play_repository
    uow.track_skips = mock_track_skip_repository
    uow.taste_profiles = mock_taste_profile_repository
    uow.taste_builds = mock_taste_build_repository
    uow.blacklist = mock_blacklist_repository
    uow.playlists = mock_playlist_repository
    uow.llm_usage = mock_llm_usage_repository
    uow.llm_budgets = mock_llm_budget_repository
    uow.jobs = mock_job_repository
    return uow


# --- Entity Mocks ---


@pytest.fixture
def user(request: pytest.FixtureRequest) -> User:
    return UserFactory.build(**getattr(request, "param", {}))


@pytest.fixture
def token_payload(request: pytest.FixtureRequest) -> OAuthProviderTokenPayload:
    return OAuthProviderTokenPayloadFactory.build(**getattr(request, "param", {}))


@pytest.fixture
def auth_state(request: pytest.FixtureRequest, user: User) -> OAuthProviderState:
    params = getattr(request, "param", {})
    params.setdefault("user_id", user.id)

    return OAuthProviderStateFactory.build(**params)


@pytest.fixture
def auth_token(request: pytest.FixtureRequest, user: User) -> OAuthProviderUserToken:
    params = getattr(request, "param", {})
    params.setdefault("user_id", user.id)

    return OAuthProviderUserTokenFactory.build(**params)


@pytest.fixture
def taste_profile(request: pytest.FixtureRequest, user: User) -> TasteProfile:
    params = getattr(request, "param", {})
    params.setdefault("user_id", user.id)

    return TasteProfileFactory.build(**params)


# --- Value objects ---


@pytest.fixture
def discovery_artist_strategy(request: pytest.FixtureRequest) -> DiscoveryArtistStrategy:
    return DiscoveryArtistStrategyFactory.build(**getattr(request, "param", {}))


# --- Client Mocks ---


@pytest.fixture
def mock_provider_oauth(token_payload: OAuthProviderTokenPayload) -> mock.AsyncMock:
    return mock.AsyncMock(
        spec=SpotifyOAuthAdapter,
        refresh_access_token=mock.AsyncMock(return_value=token_payload),
    )


@pytest.fixture
def mock_provider_library() -> mock.AsyncMock:
    return mock.AsyncMock(spec=ProviderLibraryPort, provider=MusicProvider.SPOTIFY)


@pytest.fixture
def mock_album_cover_cache() -> mock.AsyncMock:
    return mock.AsyncMock(spec=AlbumCoverCachePort)


@pytest.fixture
def mock_job_progress_cache() -> mock.AsyncMock:
    return mock.AsyncMock(spec=JobProgressCachePort)


@pytest.fixture
def mock_streaming_history() -> mock.AsyncMock:
    port = mock.AsyncMock(spec=ProviderStreamingHistoryPort)
    port.file_pattern = "Streaming_History_Audio_*.json"
    port.parse_file.return_value = ([], StreamingHistoryFileStats())
    return port


@pytest.fixture
def mock_file_storage() -> mock.AsyncMock:
    return mock.AsyncMock(spec=FileStoragePort)


@pytest.fixture
def mock_advisor() -> mock.AsyncMock:
    return mock.AsyncMock(spec=AdvisorPort, **{"pop_usages.return_value": []})


@pytest.fixture
def mock_progress() -> mock.AsyncMock:
    return mock.AsyncMock(spec=ProgressPort)


# --- Service Mocks ---


@pytest.fixture
def mock_enricher() -> mock.AsyncMock:
    return mock.AsyncMock(spec=TrackEnricherPort, **{"pop_usages.return_value": []})


# --- Adapters ---


@pytest.fixture
async def spotify_oauth(mock_rate_limiter: mock.AsyncMock) -> AsyncGenerator[SpotifyOAuthAdapter]:
    async with SpotifyOAuthAdapter(
        client_id="dummy-client-id",
        client_secret="dummy-client-secret",
        rate_limiter=mock_rate_limiter,
        rate_limit=RateLimit(hits=20, period=timedelta(seconds=30)),
        redirect_uri=HttpUrl("https://app.example.com/spotify/callback"),
        max_retry_wait=5,
    ) as client:
        yield client


@pytest.fixture
def spotify_session_client(
    user: User,
    auth_token: OAuthProviderUserToken,
    mock_uow: mock.AsyncMock,
    spotify_oauth: SpotifyOAuthAdapter,
) -> SpotifyOAuthSessionClient:
    return SpotifyOAuthSessionClient(
        user=user,
        auth_token=auth_token,
        uow=mock_uow,
        oauth_client=spotify_oauth,
    )


@pytest.fixture
def spotify_library(
    user: User,
    spotify_session_client: SpotifyOAuthSessionClient,
) -> SpotifyLibraryAdapter:
    return SpotifyLibraryAdapter(
        user=user,
        session_client=spotify_session_client,
    )


@pytest.fixture
async def openrouter_advisor() -> AsyncGenerator[OpenRouterAdvisorAdapter]:
    async with OpenRouterAdvisorAdapter(
        client=OpenRouterClient(api_key="dummy-api-key", max_retry_wait=5),
        llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
    ) as advisor:
        yield advisor


@pytest.fixture
async def openrouter_enricher() -> AsyncGenerator[OpenRouterTrackEnricherAdapter]:
    async with OpenRouterTrackEnricherAdapter(
        client=OpenRouterClient(api_key="dummy-api-key", max_retry_wait=5),
        llm=LLMSettings(MODEL="google/gemini-2.5-flash-lite", REASONING_EFFORT=ReasoningEffort.LOW),
    ) as enricher:
        yield enricher


@pytest.fixture
async def openrouter_profiler() -> AsyncGenerator[OpenRouterTasteProfileAdapter]:
    async with OpenRouterTasteProfileAdapter(
        client=OpenRouterClient(api_key="dummy-api-key", max_retry_wait=5),
        segment_llm=LLMSettings(MODEL="google/gemini-2.5-flash-lite", REASONING_EFFORT=ReasoningEffort.LOW),
        merge_llm=LLMSettings(MODEL="google/gemini-2.5-flash", REASONING_EFFORT=ReasoningEffort.LOW),
        reflect_llm=LLMSettings(MODEL="google/gemini-2.5-pro", REASONING_EFFORT=ReasoningEffort.HIGH),
    ) as profiler:
        yield profiler


# --- Services ---
