from typing import Self

from pydantic import EmailStr
from pydantic import Field
from pydantic import NameEmail
from pydantic import SecretStr
from pydantic import field_validator
from pydantic import model_validator
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from museflow import BASE_DIR
from museflow.infrastructure.types import SmtpSecurity


class SmtpSettings(BaseSettings):
    """The SMTP relay the emails go through: a mailbox's or a sending service's, Mailpit in development."""

    model_config = SettingsConfigDict(
        env_prefix="SMTP_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a password, and a model validator's
        # error would hold every value of the class
        hide_input_in_errors=True,
    )

    HOST: str = "127.0.0.1"
    PORT: int = Field(default=587, ge=1, le=65535)
    SECURITY: SmtpSecurity = "starttls"
    USERNAME: str | None = None
    PASSWORD: SecretStr | None = None

    # The sender the recipients see: "MuseFlow <noreply@example.com>"
    FROM: NameEmail
    # The mailbox of the app's own that gets the decoys, the emails that answer a request for an address with no
    # account, or one that may not register: a real mailbox, never one that bounces (example.com). The sender's address
    # if unset, which works only if it is a real mailbox too, not a noreply@ address that bounces.
    DECOY_RECIPIENT: EmailStr | None = None

    # The email is sent inside the request: a stuck relay must fail it, not hold it
    TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)

    @field_validator("USERNAME", "PASSWORD", mode="before")
    @classmethod
    def empty_credential_is_none(cls, value: str | None) -> str | None:
        # An empty SMTP_USERNAME= reads as "not set": the tests clear this way the credentials of a relay in .env
        return value or None

    @model_validator(mode="after")
    def check_credentials(self) -> Self:
        if (self.USERNAME is None) != (self.PASSWORD is None):
            raise ValueError("SMTP_USERNAME and SMTP_PASSWORD go together")

        # Credentials sent in clear are a configuration mistake far more often than a choice
        if self.USERNAME is not None and self.SECURITY == "none":
            raise ValueError(
                "SMTP_USERNAME and SMTP_PASSWORD need SMTP_SECURITY starttls or tls, not to travel in clear"
            )

        return self


smtp_settings = SmtpSettings()
