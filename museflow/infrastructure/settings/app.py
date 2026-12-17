from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated
from typing import Literal

from pydantic import EmailStr
from pydantic import Field
from pydantic import HttpUrl
from pydantic import SecretStr
from pydantic import field_validator
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR
from museflow.application.inputs.user import Email
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.value_objects.rate_limit import RateLimit
from museflow.infrastructure.types import FileStorageBackend
from museflow.infrastructure.types import LogHandler
from museflow.infrastructure.types import LogLevel


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MUSEFLOW_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key or a password, and a model
        # validator's error would hold every value of the class
        hide_input_in_errors=True,
    )

    DEBUG: bool = False
    # Swagger, ReDoc and /openapi.json: a map of the whole API for anyone, so off by default. The clients read the
    # committed openapi.json (`make openapi`), not the route
    API_DOCS_ENABLED: bool = False

    CLI_DEFAULT_EMAIL: EmailStr | None = None
    # Port of the redirect URI of `provider connect`, see `cli_oauth_redirect_uri`: one where nothing listens, so that
    # the page doesn't load and no service (the API) receives the code.
    CLI_OAUTH_REDIRECT_PORT: int = Field(default=65535, ge=1, le=65535)

    LOCALE: str = Field(default="en-US", pattern=r"^[a-z]{2}-[A-Z]{2}$")

    # The JWT access tokens of the API. The key signs them: whoever holds it can sign in as any user. To rotate it,
    # move it to the fallbacks, set a new one, then drop the fallback once JWT_EXPIRE_MINUTES have passed: see
    # docs/technical/api-authentication.md
    JWT_SIGNING_KEY: SecretStr = Field(..., min_length=32)
    # Former keys, which still verify the tokens they signed until these expire
    JWT_SIGNING_KEY_FALLBACKS: list[Annotated[SecretStr, Field(min_length=32)]] = Field(default_factory=list)
    # HMAC only: the key is a shared secret, which an asymmetric algorithm would take for a public key
    JWT_ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"
    # Short: a stolen access token works until it expires, as nothing checks it but its signature and its session
    JWT_EXPIRE_MINUTES: int = Field(default=15, ge=1)
    # A session nobody refreshes for this long ends; each refresh starts it again
    SESSION_EXPIRE_DAYS: int = Field(default=30, ge=1)

    # The web client, whose pages the links of the emails open: no default, a wrong one would send dead links. HTTPS
    # but on the machine itself: a link carries a secret that creates an account. Its page, which reads the secret
    # from the fragment, should send `Referrer-Policy: no-referrer`.
    WEB_BASE_URL: HttpUrl
    # The only addresses that may register through the API, as JSON. None: open to all, for development; []: closed to
    # all. Production sets it, as each account brings its own LLM budget.
    # Accepted risk: it does not bound the accounts of a listed user, who may move theirs to another address, then
    # register the first one again; the list holds trusted people only.
    REGISTRATION_ALLOWED_EMAILS: frozenset[Email] | None = None
    # A registration link must outlive the wait for an email and a day away from the mailbox, not much more: it opens
    # the account
    REGISTRATION_LINK_EXPIRE_HOURS: int = Field(default=24, ge=1)
    # Short: whoever asks a reset waits for its email, and the link hands the account over to whoever reads it
    PASSWORD_RESET_LINK_EXPIRE_MINUTES: int = Field(default=60, ge=1)
    # As a registration's: the link proves the new mailbox is its owner's, it hands no account over
    EMAIL_CHANGE_LINK_EXPIRE_HOURS: int = Field(default=24, ge=1)

    # Encrypts the provider OAuth tokens at rest. To rotate it, move it to the fallbacks, set a new one, run
    # `provider reencrypt-tokens`, then drop the fallback: see docs/user-guide/cli/commands/provider.md
    PROVIDER_TOKEN_ENCRYPTION_KEY: SecretStr = Field(..., min_length=32)
    # Former keys, which still decrypt the tokens they encrypted until these are encrypted again
    PROVIDER_TOKEN_ENCRYPTION_KEY_FALLBACKS: list[Annotated[SecretStr, Field(min_length=32)]] = Field(
        default_factory=list
    )

    LOG_LEVEL_API: LogLevel = "WARNING"
    LOG_HANDLERS_API: list[LogHandler] = ["console"]

    LOG_LEVEL_CLI: LogLevel = "WARNING"
    LOG_HANDLERS_CLI: list[LogHandler] = ["console"]

    # INFO by default: a job's progress goes to the logs, so that a running job can be told from a stuck one
    LOG_LEVEL_WORKER: LogLevel = "INFO"
    LOG_HANDLERS_WORKER: list[LogHandler] = ["console"]

    LOG_LEVEL_THIRD_PARTY: LogLevel = "WARNING"

    # The traces and the metrics of the API, the workers and the relay, never the CLI's. Off by default: the tests and
    # a host process pay nothing. Where they go and how many are kept read the standard OTEL_* variables
    # (OTEL_EXPORTER_OTLP_ENDPOINT, OTEL_TRACES_SAMPLER, OTEL_METRIC_EXPORT_INTERVAL, ...), which every backend's
    # documentation speaks.
    TELEMETRY_ENABLED: bool = False

    HTTP_MAX_RETRIES: int = 5

    # Where the files are kept between their upload and their processing (streaming history exports). The API and the
    # workers must see the same ones: `s3` reads the S3_* settings, `local` needs a volume they share.
    FILE_STORAGE: FileStorageBackend = "local"
    # Root of the local storage, one directory per user
    FILE_STORAGE_DIR: Path = BASE_DIR / ".storage"

    # The streaming history export is an untrusted zip archive: a small one may extract to far more (a zip bomb). Its
    # size as uploaded is capped by the reverse proxy, the rest here.
    # The entries of the archive: a bomb may hold millions of tiny ones, which take time and memory just to list
    HISTORY_UPLOAD_ARCHIVE_MAX_ENTRIES: int = Field(default=1000, ge=1)
    # One file once decompressed: the import reads it whole, so the cap bounds the memory of a process
    HISTORY_EXTRACTED_FILE_MAX_SIZE_MB: int = Field(default=100, ge=1)
    # All the files kept, once decompressed: bounds the disk
    HISTORY_EXTRACTED_TOTAL_MAX_SIZE_MB: int = Field(default=1024, ge=1)
    # The plays and skips of an import, which holds them all in memory: millions of small entries pass the caps on the
    # sizes. At this cap, an export where each play is a new track takes a process to about 430 MB; a heavy listener
    # needs over ten years to reach it.
    # Accepted risk: with every name near its maximum length too, a forged export takes 1.5 GB, and may have a worker
    # killed for lack of memory; the database is not affected.
    HISTORY_IMPORT_MAX_ENTRIES: int = Field(default=500_000, ge=1)

    # Processes of a worker, each running one task at a time with a database pool of its own: the database sees up to
    # WORKER_CONCURRENCY × (DATABASE_POOL_SIZE + DATABASE_MAX_OVERFLOW) connections from one worker.
    WORKER_CONCURRENCY: int = Field(default=2, ge=1)
    # A task that fails on a transient error (the database or the network unreachable) is retried with an exponential
    # backoff, capped at WORKER_TASK_RETRY_BACKOFF_MAX_SECONDS; a worker process lost mid-task counts as a retry too.
    WORKER_TASK_MAX_RETRIES: int = Field(default=5, ge=0)
    WORKER_TASK_RETRY_BACKOFF_MAX_SECONDS: int = Field(default=600, ge=1)
    # A running job sends its heartbeat at this pace; the sweeper, every WORKER_SWEEP_INTERVAL, fails one silent for
    # WORKER_JOB_STALLED_AFTER, and deletes the ended jobs older than WORKER_JOB_RETENTION. Between two tries no one
    # sends it: the silence must outlast a retry's backoff and its wait in the queue.
    WORKER_JOB_HEARTBEAT_INTERVAL: timedelta = timedelta(seconds=60)
    WORKER_JOB_STALLED_AFTER: timedelta = timedelta(hours=1)
    WORKER_JOB_RETENTION: timedelta = timedelta(days=30)
    WORKER_SWEEP_INTERVAL: timedelta = timedelta(minutes=5)
    # The pace a client polls a job not ended at, sent as Retry-After: a job runs for seconds to minutes, and a request
    # costs a database read
    JOB_POLL_INTERVAL_SECONDS: int = Field(default=5, ge=1)

    # The most a user may spend on LLM calls per period, in USD, before the API refuses their paid jobs; a period left
    # out has no cap. A user's own budgets (`llm budget set`) take precedence. JSON: {"day": 0.5, "week": 2}
    LLM_BUDGETS: dict[LLMBudgetPeriod, Annotated[Decimal, Field(ge=0)]] = Field(
        default_factory=lambda: {LLMBudgetPeriod.WEEK: Decimal(2)}
    )
    # What the service may spend per period on what it pays itself, the enrichment of the catalog, in USD, apart from
    # any user's budget: a scheduled run stops at it, a run from the CLI never does. JSON, as above.
    LLM_SERVICE_BUDGETS: dict[LLMBudgetPeriod, Annotated[Decimal, Field(ge=0)]] = Field(
        default_factory=lambda: {LLMBudgetPeriod.WEEK: Decimal(2)}
    )
    # How often the worker enriches the tracks still without tags, paid by the service. None: never, so that starting
    # the stack or restoring a backup never starts paid calls on its own.
    ENRICH_SCHEDULE_INTERVAL: timedelta | None = Field(default=None, ge=timedelta(minutes=5), le=timedelta(days=7))
    # A scheduled run only pays for each listener's most played tracks, ranked over their whole library: on a
    # measured history of 10,000 tracks, the 3,000 first hold 91% of the plays.
    ENRICH_MAX_TRACKS_PER_LISTENER: int = Field(default=3000, ge=1, le=1_000_000)

    # The rate limits of the authentication, shared by the API processes in Redis. JSON, the period in seconds or
    # ISO 8601: {"hits": 10, "period": 900}. The login counts failures only, the routes sending an email every attempt.
    RATE_LIMIT_LOGIN_EMAIL_IP: RateLimit = RateLimit(hits=10, period=timedelta(minutes=15))
    # Loose, against a botnet. Accepted risk: someone failing on purpose from many addresses, 100 times an hour, keeps
    # the owner of the email locked out; a cookie per device that logged in before would spare them, not worth it yet.
    RATE_LIMIT_LOGIN_EMAIL: RateLimit = RateLimit(hits=100, period=timedelta(hours=1))
    # Looser than per email and address: the people of one home or office share an address
    RATE_LIMIT_LOGIN_IP: RateLimit = RateLimit(hits=30, period=timedelta(minutes=15))
    # Shared by the routes that email an address a stranger types (registration, password reset, email change): each
    # request sends one. Accepted risk: a registration sends its link to the address typed, a bogus one bouncing,
    # which weighs on the reputation of the sender; this limit keeps them to a few an hour
    RATE_LIMIT_EMAIL_IP: RateLimit = RateLimit(hits=5, period=timedelta(hours=1))
    # Whoever asks, from wherever, through any of those routes, the owner of an address gets a few emails an hour at
    # most. Accepted risk: someone asking on purpose keeps the owner from registering, resetting their password or
    # moving their account to it; a limit per recipient and client address, stricter, next to a looser one, as the
    # login's, would spare them.
    RATE_LIMIT_EMAIL_RECIPIENT: RateLimit = RateLimit(hits=3, period=timedelta(hours=1))
    # Failures only: whoever holds a stolen access token gets a few guesses of the password, not a brute force
    RATE_LIMIT_ACCOUNT_CHANGE_USER: RateLimit = RateLimit(hits=5, period=timedelta(minutes=15))

    # The passwords hashed at once by one process, each taking tens of MiB: the others wait their turn
    PASSWORD_HASHING_THREADS: int = Field(default=2, ge=1)

    TASTE_PROFILE_BUILD_THROTTLING_SLEEP_SECONDS: float = 0.0
    # How long a build holds its profile without saving a checkpoint; longer than its slowest period.
    TASTE_PROFILE_BUILD_LEASE_MINUTES: int = Field(default=15, ge=1)

    # Artists asked and tracks picked per attempt, against the playlist size: the per-artist cap and the advisor
    # returning fewer picks than asked both eat into them.
    DISCOVERY_ADVISOR_LIMIT_RATIO: float = 1.5
    DISCOVERY_ARTIST_TRACKS_PAGES: int = Field(default=2, ge=1)  # pages of 10 search results per suggested artist
    # Per query of the catalogue search (one per release year range on Spotify), for an artist whose own tracks the
    # request asks for: the plain search's first pages hold only their best-known tracks
    DISCOVERY_REQUESTED_ARTIST_TRACKS_PAGES: int = Field(default=10, ge=1)
    DISCOVERY_MAX_ATTEMPTS: int = 3
    DISCOVERY_MAX_TRACKS_PER_ARTIST: int = 3
    DISCOVERY_BLACKLIST_SCORE_THRESHOLD: int = 3
    DISCOVERY_LIKED_SCORE_THRESHOLD: int = 7
    DISCOVERY_LIKED_TRACKS_LIMIT: int = 200  # 200 is a quality cap, not a technical constraint (higher is noise)
    DISCOVERY_DISLIKED_SCORE_THRESHOLD: int = 2
    DISCOVERY_DISLIKED_TRACKS_LIMIT: int = 50
    DISCOVERY_COVERED_ARTISTS_LIMIT: int = 100  # 0 sends none

    # `playlist explore`: the favourites drawn from (ratings first, then plays), then searched per round; 5 per round
    # fill 10 tracks at 3 per artist, with room for those whose unknown tracks don't fit. The picks, the catalogue
    # search, the rounds and the per-artist cap follow the DISCOVERY_ settings above.
    EXPLORE_ARTISTS_LIMIT: int = Field(default=20, ge=1)
    EXPLORE_ARTISTS_PER_ATTEMPT: int = Field(default=5, ge=1)
    # Artists whose catalogue is searched at the same time, each with SPOTIFY_SEARCH_CONCURRENCY queries in flight:
    # 4 artists (16 queries) met 22 to 28 retried 429s in a measured run; 1 keeps the 4 queries of a single artist's
    # search
    EXPLORE_ARTISTS_CONCURRENCY: int = Field(default=1, ge=1)

    STATS_BAYESIAN_CONFIDENCE: int = 5

    BACKEND_CORS_ALLOW_ORIGINS: list[HttpUrl | Literal["*"]] = Field(default_factory=list)
    BACKEND_CORS_ALLOW_METHODS: list[str] = Field(default=["HEAD", "GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    BACKEND_CORS_ALLOW_HEADERS: list[str] = Field(
        default=[
            "Content-Type",
            "Authorization",
            "X-Requested-With",
            "Accept",
            "Origin",
            "X-Request-ID",
        ]
    )
    BACKEND_CORS_ALLOW_CREDENTIALS: bool = False
    BACKEND_CORS_EXPOSE_HEADERS: list[str] = [
        "Content-Disposition",
        "Retry-After",
        "X-Total-Count",
        "X-Response-Time",
        "X-Request-ID",
    ]
    BACKEND_CORS_MAX_AGE: int = 600

    @field_validator("WEB_BASE_URL")
    @classmethod
    def web_base_url_https(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https" and value.host not in {"localhost", "127.0.0.1"}:
            raise ValueError("MUSEFLOW_WEB_BASE_URL must use https, except on localhost")
        return value

    @field_validator("CLI_DEFAULT_EMAIL", mode="before")
    @classmethod
    def empty_cli_default_email_is_none(cls, value: str | None) -> str | None:
        # An empty MUSEFLOW_CLI_DEFAULT_EMAIL= reads as "not set", not as an invalid email. Not env_ignore_empty: an
        # empty variable would no longer override .env, and an empty value could no longer be set on purpose.
        return value or None

    @property
    def cli_oauth_redirect_uri(self) -> HttpUrl:
        """Where the provider sends the browser back after the consent of `provider connect`, registered with each
        provider.

        On the loopback address, so the code never leaves the machine running the command; nothing listens there: the
        user pastes the URL of that page into the terminal.
        """
        return HttpUrl(f"http://127.0.0.1:{self.CLI_OAUTH_REDIRECT_PORT}/cli/callback")


app_settings = AppSettings()
