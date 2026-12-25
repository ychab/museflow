from typing import Self

from pydantic import Field
from pydantic import RedisDsn
from pydantic import Secret
from pydantic import SecretStr
from pydantic import model_validator
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR


class RedisSettings(BaseSettings):
    """The Redis holding the state every process shares: the rate limits, and for a while the album covers
    and the progress of the running jobs.

    Either a complete URL (`REDIS_URL`, as the containers get it), or its components (host, port, password,
    database), from which the URL is built.
    """

    model_config = SettingsConfigDict(
        env_prefix="REDIS_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key or a password, and a model
        # validator's error would hold every value of the class
        hide_input_in_errors=True,
    )

    # Option 1: the complete URL, its password included: redis://:password@host:6379/0
    URL: Secret[RedisDsn] | None = None

    # Option 2: its components (development); the docker image asks for no password
    HOST: str | None = None
    PORT: int | None = None
    PASSWORD: SecretStr | None = None
    DB: int = Field(default=0, ge=0)

    # Starts every key: the processes of one deployment share it, another deployment (the tests) uses its own
    KEY_PREFIX: str = Field(default="museflow", min_length=1)

    # A rate limit is checked inside a request: a stuck Redis must fail it fast, not hold it
    SOCKET_TIMEOUT_SECONDS: float = Field(default=1.0, gt=0)

    @model_validator(mode="after")
    def build_or_validate_url(self) -> Self:
        if self.URL is not None:
            return self

        if self.HOST is None or self.PORT is None:
            required_fields = {"HOST": self.HOST, "PORT": self.PORT}
            missing = [field_name for field_name, field_value in required_fields.items() if field_value is None]
            raise ValueError(
                f"REDIS_URL not provided. The following component fields are required: {', '.join(missing)}"
            )

        url = RedisDsn.build(
            scheme="redis",
            host=self.HOST,
            port=self.PORT,
            password=self.PASSWORD.get_secret_value() if self.PASSWORD is not None else None,
            path=str(self.DB),
        )
        self.URL = Secret(url)

        return self


redis_settings = RedisSettings()
