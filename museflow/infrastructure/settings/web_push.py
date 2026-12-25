import base64
import re
from typing import Annotated
from typing import Final
from typing import Self

from pydantic import Field
from pydantic import SecretStr
from pydantic import field_validator
from pydantic import model_validator
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import PublicFormat

from museflow import BASE_DIR

# 32 bytes in unpadded base64url
_VAPID_PRIVATE_KEY_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]{43}")

# A scheme and a host, `*.` allowing its subdomains; a port only when it is not the scheme's own
PushOrigin = Annotated[
    str, Field(max_length=255, pattern=r"^https?://(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*(:[0-9]{1,5})?$")
]


class WebPushSettings(BaseSettings):
    """The notifications pushed to the browsers, through the push service of each one's vendor. Off without a key."""

    model_config = SettingsConfigDict(
        env_prefix="WEB_PUSH_",
        env_file=[BASE_DIR / ".env"],
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # A refused value stays out of the error, printed at startup: it may be a key or a password, and a model
        # validator's error would hold every value of the class
        hide_input_in_errors=True,
    )

    # Identifies this server to the push services (VAPID, RFC 8292): the browsers subscribe with its public key,
    # derived from this one. Changing it ends every subscription, until each client subscribes again.
    VAPID_PRIVATE_KEY: SecretStr | None = None
    # Whom a push service writes to when our requests go wrong: "mailto:admin@example.com"
    VAPID_SUBJECT: Annotated[str, Field(max_length=255, pattern=r"^mailto:[^@\s]+@[^@\s]+$")] | None = None

    # The push services the server may call, at an address each client gives: any other is refused, or a user would
    # have the server call the hosts of its own network. HTTPS, but for a local test server.
    ENDPOINT_ORIGINS: Annotated[list[PushOrigin], Field(max_length=50)] = [
        "https://fcm.googleapis.com",
        "https://updates.push.services.mozilla.com",
        "https://*.push.apple.com",
        "https://*.notify.windows.com",
    ]

    # The whole of one send, never tried again
    TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=60)

    @field_validator("VAPID_PRIVATE_KEY", "VAPID_SUBJECT", mode="before")
    @classmethod
    def empty_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("VAPID_PRIVATE_KEY")
    @classmethod
    def check_vapid_private_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            cls._derive_public_key(value)
        return value

    @model_validator(mode="after")
    def check_vapid_subject(self) -> Self:
        if self.VAPID_PRIVATE_KEY is not None and self.VAPID_SUBJECT is None:
            raise ValueError("WEB_PUSH_VAPID_PRIVATE_KEY needs WEB_PUSH_VAPID_SUBJECT")
        return self

    @property
    def vapid_public_key(self) -> str | None:
        """What a browser subscribes with (its `applicationServerKey`), in unpadded base64url; None: push is off."""
        return self._derive_public_key(self.VAPID_PRIVATE_KEY) if self.VAPID_PRIVATE_KEY is not None else None

    @staticmethod
    def _derive_public_key(private_key: SecretStr) -> str:
        value = private_key.get_secret_value()
        if not _VAPID_PRIVATE_KEY_PATTERN.fullmatch(value):
            raise ValueError("WEB_PUSH_VAPID_PRIVATE_KEY must be 32 bytes in base64url, without padding")

        # Raises a ValueError on a number that is no key of the curve
        key = ec.derive_private_key(int.from_bytes(base64.urlsafe_b64decode(f"{value}=")), ec.SECP256R1())
        point = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)

        return base64.urlsafe_b64encode(point).rstrip(b"=").decode()


web_push_settings = WebPushSettings()
