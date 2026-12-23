from datetime import timedelta

from pydantic import AnyUrl
from pydantic import Field
from pydantic import HttpUrl
from pydantic import SecretStr
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR
from museflow.domain.value_objects.rate_limit import RateLimit


class SpotifySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SPOTIFY_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key or a password, and a model
        # validator's error would hold every value of the class
        hide_input_in_errors=True,
    )

    CLIENT_ID: str
    CLIENT_SECRET: SecretStr

    BASE_URL: HttpUrl = Field(default=HttpUrl("https://api.spotify.com/v1"))
    AUTH_ENDPOINT: HttpUrl = Field(default=HttpUrl("https://accounts.spotify.com/authorize"))
    TOKEN_ENDPOINT: HttpUrl = Field(default=HttpUrl("https://accounts.spotify.com/api/token"))

    # The redirect URIs an API client may ask for (its web page, its app scheme), each registered with Spotify: the
    # provider sends the browser back to the client, which hands the code to the API. Empty: the API connects no one.
    REDIRECT_URIS: list[AnyUrl] = Field(default_factory=list)

    # Off only for a local test server with a self-signed certificate (WireMock)
    VERIFY_SSL: bool = True
    HTTP_TIMEOUT: float = 30.0
    HTTP_MAX_RETRIES: int = 5
    HTTP_MAX_RETRY_WAIT: int = 60
    # Searches run at the same time for one artist's catalogue, one per release year range: few enough for the
    # rate limit, whose 429 is retried after its Retry-After
    SEARCH_CONCURRENCY: int = Field(default=4, ge=1)

    TOKEN_BUFFER_SECONDS: int = 60 * 5

    # The album covers of a page are asked while the client waits: past this, in seconds, it gets them without
    CATALOG_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0)

    # A user waits for the answer (play, pause): past these, in seconds, they get an error rather than a late song.
    # The first is for the whole call, retries included, the second for one wait of the rate limit
    INTERACTIVE_TIMEOUT: float = Field(default=5.0, gt=0)
    INTERACTIVE_MAX_RETRY_WAIT: int = Field(default=3, ge=0)

    # The calls of every process, shared in Redis: Spotify limits the application over a rolling 30 s window, at a
    # rate it doesn't publish. Measured on 2026-12-01: 100 searches in 2 s met no 429, 250 in a row met 6. A 429 still
    # pauses every process for its Retry-After. JSON, the period in seconds or ISO 8601: {"hits": 100, "period": 30}
    RATE_LIMIT: RateLimit = RateLimit(hits=100, period=timedelta(seconds=30))


spotify_settings = SpotifySettings()
