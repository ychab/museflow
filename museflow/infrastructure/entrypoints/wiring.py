import uuid
from collections.abc import AsyncGenerator
from collections.abc import Iterator
from concurrent.futures import Executor
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

from pydantic import AnyUrl

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker

from obstore.store import S3Store
from redis.asyncio import Redis

from museflow.application.ports.advisor import AdvisorPort
from museflow.application.ports.archive import ArchivePort
from museflow.application.ports.cache import AlbumCoverCachePort
from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.email import EmailSenderPort
from museflow.application.ports.enricher import TrackEnricherPort
from museflow.application.ports.identity import IdentityProviderPort
from museflow.application.ports.notifier import UserNotifierPort
from museflow.application.ports.profiler import TasteProfilerPort
from museflow.application.ports.progress import ProgressPort
from museflow.application.ports.providers.catalog import ProviderCatalogPort
from museflow.application.ports.providers.history import ProviderStreamingHistoryPort
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.providers.oauth import ProviderOAuthPort
from museflow.application.ports.push import PushNotificationSenderPort
from museflow.application.ports.rate_limiter import RateLimiterPort
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.security import StateTokenGeneratorPort
from museflow.application.ports.security import TokenCipherPort
from museflow.application.ports.storage import FileStoragePort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.provider_token_get import get_provider_token
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.exceptions import ProviderAuthTokenNotFoundError
from museflow.infrastructure.adapters.advisors.openrouter.client import OpenRouterAdvisorAdapter
from museflow.infrastructure.adapters.archive.zip import ArchiveLimits
from museflow.infrastructure.adapters.archive.zip import ZipArchiveAdapter
from museflow.infrastructure.adapters.cache.redis import RedisAlbumCoverCache
from museflow.infrastructure.adapters.cache.redis import RedisJobProgressCache
from museflow.infrastructure.adapters.common.llm.client import OpenRouterClient
from museflow.infrastructure.adapters.common.llm.usage import LLMUsageMeter
from museflow.infrastructure.adapters.database.unit_of_work import SQLUnitOfWork
from museflow.infrastructure.adapters.email.notifier import EmailUserNotifier
from museflow.infrastructure.adapters.email.smtp import SmtpEmailSender
from museflow.infrastructure.adapters.enrichers.openrouter.client import OpenRouterTrackEnricherAdapter
from museflow.infrastructure.adapters.identity.google.client import GoogleIdentityProvider
from museflow.infrastructure.adapters.profilers.openrouter.client import OpenRouterTasteProfileAdapter
from museflow.infrastructure.adapters.progress.composite import CompositeProgressAdapter
from museflow.infrastructure.adapters.progress.job import JobProgressAdapter
from museflow.infrastructure.adapters.progress.log import LogProgressAdapter
from museflow.infrastructure.adapters.providers.spotify.catalog import SpotifyCatalogAdapter
from museflow.infrastructure.adapters.providers.spotify.history import SpotifyStreamingHistoryAdapter
from museflow.infrastructure.adapters.providers.spotify.library import SpotifyLibraryFactory
from museflow.infrastructure.adapters.providers.spotify.oauth import SpotifyOAuthAdapter
from museflow.infrastructure.adapters.providers.spotify.token import SpotifyAppToken
from museflow.infrastructure.adapters.push.web_push import WebPushNotificationSender
from museflow.infrastructure.adapters.rate_limiter.redis import RedisRateLimiter
from museflow.infrastructure.adapters.security import AesSivTokenCipher
from museflow.infrastructure.adapters.security import Argon2PasswordHasher
from museflow.infrastructure.adapters.security import JwtAccessTokenManager
from museflow.infrastructure.adapters.security import Sha256EmailTokenManager
from museflow.infrastructure.adapters.security import Sha256RefreshTokenManager
from museflow.infrastructure.adapters.security import SystemStateTokenGenerator
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.adapters.storage.s3 import S3FileStorage
from museflow.infrastructure.resources.postgresql import create_engine_from_settings
from museflow.infrastructure.resources.postgresql import create_session_factory
from museflow.infrastructure.resources.redis import create_redis_client_from_settings
from museflow.infrastructure.resources.s3 import create_s3_store_from_settings
from museflow.infrastructure.settings.app import app_settings
from museflow.infrastructure.settings.google import google_settings
from museflow.infrastructure.settings.openrouter import openrouter_settings
from museflow.infrastructure.settings.redis import redis_settings
from museflow.infrastructure.settings.smtp import smtp_settings
from museflow.infrastructure.settings.spotify import spotify_settings
from museflow.infrastructure.settings.web_push import web_push_settings


class Wiring:
    """Builds the adapters of one process, for every entrypoint, from the settings and the resources it holds.

    The composition root of the process: it holds the process resources and builds the adapters (what other stacks
    call a DI container). Framework-free: an entrypoint opens one per process (`open`) and hands it to its own code,
    the CLI logic or the FastAPI dependencies. Each `build_*` returns a new instance the caller owns: an async context
    manager when the adapter holds a client to close.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        redis_client: Redis,
        password_hashing_executor: Executor,
        s3_store: S3Store | None = None,
    ) -> None:
        """`s3_store`: the bucket of the uploaded files; None keeps them on the disk."""
        self._session_factory = session_factory
        self._redis_client = redis_client
        self._password_hashing_executor = password_hashing_executor
        self._s3_store = s3_store
        self._spotify_app_token = SpotifyAppToken(buffer_seconds=spotify_settings.TOKEN_BUFFER_SECONDS)

    @classmethod
    @asynccontextmanager
    async def open(cls) -> AsyncGenerator[Self]:
        """The wiring of the running process.

        Its resources are created in the running event loop, which their pooled connections are bound to, and closed
        on exit.
        """
        # First, as it connects to nothing and raises on a missing setting: no other resource is left to close
        s3_store = create_s3_store_from_settings() if app_settings.FILE_STORAGE == "s3" else None
        engine = create_engine_from_settings()
        redis_client = create_redis_client_from_settings()
        # Threads of their own: a flood of logins never makes the rest of the process wait for a thread
        password_hashing_executor = ThreadPoolExecutor(
            max_workers=app_settings.PASSWORD_HASHING_THREADS,
            thread_name_prefix="password-hashing",
        )
        try:
            yield cls(create_session_factory(engine), redis_client, password_hashing_executor, s3_store)
        finally:
            password_hashing_executor.shutdown()
            await redis_client.aclose()
            await engine.dispose()

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        """The raw sessions, for what the unit of work does not cover (the API health check)."""
        return self._session_factory

    # --- Database ---

    def build_unit_of_work(self) -> UnitOfWorkPort:
        return SQLUnitOfWork(self._session_factory, token_cipher=self.build_token_cipher())

    # --- Security ---

    def build_password_hasher(self) -> PasswordHasherPort:
        return Argon2PasswordHasher(self._password_hashing_executor)

    def build_access_token_manager(self) -> AccessTokenManagerPort:
        return JwtAccessTokenManager(
            key=app_settings.JWT_SIGNING_KEY,
            fallback_keys=app_settings.JWT_SIGNING_KEY_FALLBACKS,
        )

    def build_refresh_token_manager(self) -> RefreshTokenManagerPort:
        return Sha256RefreshTokenManager()

    def build_email_token_manager(self) -> EmailTokenManagerPort:
        return Sha256EmailTokenManager()

    def build_state_token_generator(self) -> StateTokenGeneratorPort:
        return SystemStateTokenGenerator()

    def build_token_cipher(self) -> TokenCipherPort:
        return AesSivTokenCipher(
            key=app_settings.PROVIDER_TOKEN_ENCRYPTION_KEY,
            fallback_keys=app_settings.PROVIDER_TOKEN_ENCRYPTION_KEY_FALLBACKS,
        )

    def build_identity_provider(self) -> IdentityProviderPort | None:
        """None when the login with Google is not configured."""
        client_id, client_secret = google_settings.CLIENT_ID, google_settings.CLIENT_SECRET
        if client_id is None or client_secret is None:
            return None

        return GoogleIdentityProvider(
            client_id=client_id,
            client_secret=client_secret,
            token_endpoint=google_settings.TOKEN_ENDPOINT,
            timeout=google_settings.TIMEOUT_SECONDS,
        )

    def build_rate_limiter(self) -> RateLimiterPort:
        return RedisRateLimiter(self._redis_client, key_prefix=f"{redis_settings.KEY_PREFIX}:rate_limit")

    def build_album_cover_cache(self) -> AlbumCoverCachePort:
        return RedisAlbumCoverCache(
            self._redis_client,
            key_prefix=f"{redis_settings.KEY_PREFIX}:album_cover",
            ttl=app_settings.ALBUM_COVER_CACHE_TTL,
        )

    # --- Job progress ---

    def build_job_progress_cache(self) -> JobProgressCachePort:
        return RedisJobProgressCache(
            self._redis_client,
            key_prefix=f"{redis_settings.KEY_PREFIX}:job_progress",
            # As long as a running job may stay silent before it is given up
            ttl=app_settings.WORKER_JOB_STALLED_AFTER,
        )

    def build_job_progress(self, job_id: uuid.UUID) -> ProgressPort:
        """The progress of a job run by a worker: in the logs for the operator, on the job for its client."""
        return CompositeProgressAdapter(
            [LogProgressAdapter(), JobProgressAdapter(self.build_job_progress_cache(), job_id=job_id)]
        )

    # --- Email ---

    def build_email_sender(self) -> EmailSenderPort:
        return SmtpEmailSender(
            host=smtp_settings.HOST,
            port=smtp_settings.PORT,
            security=smtp_settings.SECURITY,
            username=smtp_settings.USERNAME,
            password=smtp_settings.PASSWORD,
            sender=smtp_settings.FROM,
            timeout=smtp_settings.TIMEOUT_SECONDS,
        )

    def build_user_notifier(self) -> UserNotifierPort:
        return EmailUserNotifier(
            self.build_email_sender(),
            web_base_url=app_settings.WEB_BASE_URL,
            decoy_recipient=smtp_settings.DECOY_RECIPIENT or smtp_settings.FROM.email,
        )

    # --- Push ---

    def build_push_sender(self) -> PushNotificationSenderPort | None:
        """None when the push is not configured."""
        private_key, public_key = web_push_settings.VAPID_PRIVATE_KEY, web_push_settings.vapid_public_key
        subject = web_push_settings.VAPID_SUBJECT
        if private_key is None or public_key is None or subject is None:
            return None

        return WebPushNotificationSender(
            private_key=private_key,
            public_key=public_key,
            subject=subject,
            allowed_origins=web_push_settings.ENDPOINT_ORIGINS,
            timeout=web_push_settings.TIMEOUT_SECONDS,
        )

    # --- Files ---

    def build_file_storage(self) -> FileStoragePort:
        if self._s3_store is not None:
            return S3FileStorage(self._s3_store)
        return LocalFileStorage(root=app_settings.FILE_STORAGE_DIR)

    @contextmanager
    def build_scratch_file_storage(self) -> Iterator[FileStoragePort]:
        """A storage on the disk of this process alone, deleted with its files on exit: for what no other one reads.

        Accepted risk: a process killed meanwhile, or a deletion that fails, leaves its files in the temporary
        directory of the machine.
        """
        with TemporaryDirectory(prefix="museflow-", ignore_cleanup_errors=True) as directory:
            yield LocalFileStorage(root=Path(directory))

    def build_archive_reader(self) -> ArchivePort:
        return ZipArchiveAdapter(
            limits=ArchiveLimits(
                max_file_size=app_settings.HISTORY_EXTRACTED_FILE_MAX_SIZE_MB * 1024 * 1024,
                max_total_size=app_settings.HISTORY_EXTRACTED_TOTAL_MAX_SIZE_MB * 1024 * 1024,
                max_entries=app_settings.HISTORY_UPLOAD_ARCHIVE_MAX_ENTRIES,
            )
        )

    # --- LLM ---

    @asynccontextmanager
    async def build_advisor(
        self,
        model: str | None = None,
        meter: LLMUsageMeter | None = None,
    ) -> AsyncGenerator[AdvisorPort]:
        client = self._build_openrouter_client(meter)
        llm = openrouter_settings.ADVISOR.with_model(model)

        async with OpenRouterAdvisorAdapter(client=client, llm=llm) as advisor:
            await client.check_models({"advisor": llm})
            yield advisor

    @asynccontextmanager
    async def build_enricher(
        self,
        model: str | None = None,
        meter: LLMUsageMeter | None = None,
    ) -> AsyncGenerator[TrackEnricherPort]:
        client = self._build_openrouter_client(meter)
        llm = openrouter_settings.ENRICHER.with_model(model)

        async with OpenRouterTrackEnricherAdapter(client=client, llm=llm) as enricher:
            await client.check_models({"enricher": llm})
            yield enricher

    @asynccontextmanager
    async def build_profiler(
        self,
        segment_model: str | None = None,
        merge_model: str | None = None,
        reflect_model: str | None = None,
        meter: LLMUsageMeter | None = None,
    ) -> AsyncGenerator[TasteProfilerPort]:
        client = self._build_openrouter_client(meter)
        segment_llm = openrouter_settings.PROFILER_SEGMENT.with_model(segment_model)
        merge_llm = openrouter_settings.PROFILER_MERGE.with_model(merge_model)
        reflect_llm = openrouter_settings.PROFILER_REFLECT.with_model(reflect_model)

        async with OpenRouterTasteProfileAdapter(
            client=client,
            segment_llm=segment_llm,
            merge_llm=merge_llm,
            reflect_llm=reflect_llm,
        ) as profiler:
            await client.check_models(
                {"profiler segment": segment_llm, "profiler merge": merge_llm, "profiler reflect": reflect_llm}
            )
            yield profiler

    # --- Providers ---

    @asynccontextmanager
    async def build_provider_oauth(
        self,
        provider: MusicProvider,
        redirect_uri: AnyUrl | None = None,
    ) -> AsyncGenerator[ProviderOAuthPort]:
        """The OAuth adapter of a provider: `redirect_uri`, where the provider sends the browser back, starts or ends a
        flow; without it, the adapter only refreshes tokens."""
        match provider:
            case MusicProvider.SPOTIFY:
                async with self._build_spotify_oauth(redirect_uri) as oauth_client:
                    yield oauth_client
            case _:
                raise ValueError(f"Unknown provider: {provider}")

    @asynccontextmanager
    async def build_provider_library(
        self,
        provider: MusicProvider,
        user: User,
        uow: UnitOfWorkPort,
        interactive: bool = False,
    ) -> AsyncGenerator[ProviderLibraryPort]:
        """Builds the user's provider library from their stored token: call it outside any `uow` block.

        A token refreshed during a remote call of the library is saved through a unit of work of its own, not the
        one of the use case, which may be inside a block at that moment.

        Args:
            interactive: A user waits for each call: it fails soon rather than being retried for long.

        Raises:
            ProviderAuthTokenNotFoundError: If the user never connected the provider.
        """
        auth_token = await get_provider_token(user_id=user.id, provider=provider, uow=uow)

        if auth_token is None:
            raise ProviderAuthTokenNotFoundError(f"No {provider} auth token found.")

        match provider:
            case MusicProvider.SPOTIFY:
                async with self._build_spotify_oauth(interactive=interactive) as oauth_client:
                    library_factory = SpotifyLibraryFactory(uow=self.build_unit_of_work(), oauth_client=oauth_client)
                    yield library_factory.create(user=user, auth_token=auth_token)
            case _:
                raise ValueError(f"Unknown provider: {provider}")

    @asynccontextmanager
    async def build_provider_catalog(self, provider: MusicProvider) -> AsyncGenerator[ProviderCatalogPort]:
        match provider:
            case MusicProvider.SPOTIFY:
                async with self._build_spotify_oauth() as oauth_client:
                    yield SpotifyCatalogAdapter(
                        oauth_client,
                        app_token=self._spotify_app_token,
                        timeout=spotify_settings.CATALOG_TIMEOUT_SECONDS,
                    )
            case _:
                raise ValueError(f"Unknown provider: {provider}")

    def build_streaming_history(self, provider: MusicProvider) -> ProviderStreamingHistoryPort:
        match provider:
            case MusicProvider.SPOTIFY:
                return SpotifyStreamingHistoryAdapter()
            case _:
                raise ValueError(f"Unknown provider: {provider}")

    # --- Private helpers ---

    def _build_openrouter_client(self, meter: LLMUsageMeter | None) -> OpenRouterClient:
        return OpenRouterClient(
            api_key=openrouter_settings.API_KEY.get_secret_value(),
            base_url=openrouter_settings.BASE_URL,
            verify_ssl=openrouter_settings.VERIFY_SSL,
            timeout=openrouter_settings.HTTP_TIMEOUT,
            max_retry_wait=openrouter_settings.HTTP_MAX_RETRY_WAIT,
            zdr=openrouter_settings.ZDR,
            meter=meter,
        )

    @asynccontextmanager
    async def _build_spotify_oauth(
        self,
        redirect_uri: AnyUrl | None = None,
        interactive: bool = False,
    ) -> AsyncGenerator[SpotifyOAuthAdapter]:
        async with SpotifyOAuthAdapter(
            client_id=spotify_settings.CLIENT_ID,
            client_secret=spotify_settings.CLIENT_SECRET.get_secret_value(),
            rate_limiter=self.build_rate_limiter(),
            rate_limit=spotify_settings.RATE_LIMIT,
            redirect_uri=redirect_uri,
            base_url=spotify_settings.BASE_URL,
            auth_endpoint=spotify_settings.AUTH_ENDPOINT,
            token_endpoint=spotify_settings.TOKEN_ENDPOINT,
            verify_ssl=spotify_settings.VERIFY_SSL,
            timeout=spotify_settings.INTERACTIVE_TIMEOUT if interactive else spotify_settings.HTTP_TIMEOUT,
            token_buffer_seconds=spotify_settings.TOKEN_BUFFER_SECONDS,
            max_retry_wait=(
                spotify_settings.INTERACTIVE_MAX_RETRY_WAIT if interactive else spotify_settings.HTTP_MAX_RETRY_WAIT
            ),
            total_timeout=spotify_settings.INTERACTIVE_TIMEOUT if interactive else None,
        ) as oauth_client:
            yield oauth_client
