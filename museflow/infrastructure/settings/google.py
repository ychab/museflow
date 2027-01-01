from typing import Self

from pydantic import Field
from pydantic import HttpUrl
from pydantic import SecretStr
from pydantic import field_validator
from pydantic import model_validator
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR


class GoogleSettings(BaseSettings):
    """The login with Google. Off without a client ID."""

    model_config = SettingsConfigDict(
        env_prefix="GOOGLE_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key or a password, and a model
        # validator's error would hold every value of the class
        hide_input_in_errors=True,
    )

    # The OAuth client of the Google Cloud project. Google checks the redirect URIs itself, against those registered
    # with it: none is listed here.
    CLIENT_ID: str | None = None
    CLIENT_SECRET: SecretStr | None = None

    TOKEN_ENDPOINT: HttpUrl = HttpUrl("https://oauth2.googleapis.com/token")

    # The user waits for the answer, never asked again
    TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=60)

    @field_validator("CLIENT_ID", "CLIENT_SECRET", mode="before")
    @classmethod
    def empty_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("TOKEN_ENDPOINT")
    @classmethod
    def token_endpoint_https(cls, value: HttpUrl) -> HttpUrl:
        # The answer is trusted for where it comes from, its signature is not checked. A name without a dot is a
        # container's, on a private network
        if value.scheme != "https" and value.host != "127.0.0.1" and "." in (value.host or ""):
            raise ValueError("GOOGLE_TOKEN_ENDPOINT must use https, except on localhost or between containers")
        return value

    @model_validator(mode="after")
    def check_client_secret(self) -> Self:
        if self.CLIENT_ID is not None and self.CLIENT_SECRET is None:
            raise ValueError("GOOGLE_CLIENT_ID needs GOOGLE_CLIENT_SECRET")
        return self


google_settings = GoogleSettings()
