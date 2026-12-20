from typing import Self

from pydantic import Field
from pydantic import PostgresDsn
from pydantic import Secret
from pydantic import SecretStr
from pydantic import model_validator
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR


class DatabaseSettings(BaseSettings):
    """The PostgreSQL database of the application.

    Either a complete URI (`DATABASE_URI`, as production and the CI get it), or its components (host, port, user,
    password, path), from which the URI is built.
    """

    model_config = SettingsConfigDict(
        env_prefix="DATABASE_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key or a password, and a model
        # validator's error would hold every value of the class
        hide_input_in_errors=True,
    )

    # Option 1: the complete URI, its password included
    URI: Secret[PostgresDsn] | None = None

    # Option 2: its components (development)
    HOST: str | None = None
    PORT: int | None = None
    USER: str | None = None
    PASSWORD: SecretStr | None = None
    PATH: str | None = None

    # Seconds a session may stay idle inside a transaction before PostgreSQL terminates it; 0 disables it.
    IDLE_IN_TRANSACTION_TIMEOUT: int = Field(default=60, ge=0)

    # Connections kept open per process, and extra ones opened at a peak then closed: a process uses at most their sum,
    # and every process (API workers, CLI commands) counts against PostgreSQL's max_connections (100 by default).
    POOL_SIZE: int = Field(default=5, ge=1)
    MAX_OVERFLOW: int = Field(default=10, ge=0)

    # Shows the values of a failed statement in its error, so in the logs and the traces: an email, a password hash.
    # For development, where they help to debug and the data is our own.
    SHOW_VALUES_IN_ERRORS: bool = False

    @model_validator(mode="after")
    def build_or_validate_uri(self) -> Self:
        if self.URI is not None:
            return self

        if self.HOST is None or self.PORT is None or self.USER is None or self.PASSWORD is None or self.PATH is None:
            required_fields = {
                "HOST": self.HOST,
                "PORT": self.PORT,
                "USER": self.USER,
                "PASSWORD": self.PASSWORD,
                "PATH": self.PATH,
            }
            missing = [field_name for field_name, field_value in required_fields.items() if field_value is None]
            raise ValueError(
                f"DATABASE_URI not provided. The following component fields are required: {', '.join(missing)}"
            )

        uri = PostgresDsn.build(
            scheme="postgresql+asyncpg",
            host=self.HOST,
            port=self.PORT,
            username=self.USER,
            password=self.PASSWORD.get_secret_value(),
            path=self.PATH,
        )
        self.URI = Secret(uri)

        return self


database_settings = DatabaseSettings()
