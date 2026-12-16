from pydantic import Field
from pydantic import HttpUrl
from pydantic import SecretStr
from pydantic import field_validator
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR


class S3Settings(BaseSettings):
    """The bucket of the uploaded files, at any service speaking the S3 API, for `MUSEFLOW_FILE_STORAGE=s3`."""

    model_config = SettingsConfigDict(
        env_prefix="S3_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key
        hide_input_in_errors=True,
    )

    # The service's, without the bucket: https://s3.example.com
    ENDPOINT: HttpUrl | None = None
    # Signed with each request: `auto` for the services without regions
    REGION: str = "auto"
    # For the uploads alone: the cleanup lists all of it, and its lifecycle rule deletes whatever is old
    BUCKET: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
    ACCESS_KEY_ID: str | None = None
    SECRET_ACCESS_KEY: SecretStr | None = None

    @field_validator("ENDPOINT")
    @classmethod
    def endpoint_https(cls, value: HttpUrl | None) -> HttpUrl | None:
        # The files hold IP addresses and years of listening
        if value is not None and value.scheme != "https" and value.host not in {"localhost", "127.0.0.1"}:
            raise ValueError("S3_ENDPOINT must use https, except on localhost")
        return value


s3_settings = S3Settings()
