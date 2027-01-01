import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime

from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale


@dataclass(frozen=True, kw_only=True)
class User:
    id: uuid.UUID
    # Out of the repr, so that a log of the user never reveals them
    email: str = field(repr=False)
    # None: an account opened with Google, until its owner sets a password through the reset link
    hashed_password: str | None = field(repr=False)
    locale: Locale = Locale.EN
    # The clients' own, shared by all of them: only they know the keys and the values
    client_settings: dict[str, str] = field(default_factory=dict)

    is_active: bool = True

    created_at: datetime
    updated_at: datetime

    def __str__(self) -> str:
        return str(self.id)

    @property
    def has_password(self) -> bool:
        return self.hashed_password is not None


@dataclass(frozen=True, kw_only=True)
class UserSession:
    """A login on one device, which its refresh token renews: deleting it ends its tokens."""

    id: uuid.UUID
    user_id: uuid.UUID
    # Of the current refresh token: a used one no longer matches
    refresh_token_hash: str = field(repr=False)
    # Of the token it replaced: sent again, it reveals a copy. Older ones are only refused: a forged token never ends
    # a session
    previous_refresh_token_hash: str | None = field(default=None, repr=False)
    expires_at: datetime

    created_at: datetime
    updated_at: datetime

    def is_expired(self) -> bool:
        return datetime.now(UTC) >= self.expires_at


@dataclass(frozen=True, kw_only=True)
class UserPushSubscription:
    """Where the notifications of a session's device are pushed: an address at its browser's push service."""

    id: uuid.UUID
    session_id: uuid.UUID
    # Out of the repr: whoever holds them can address the device
    endpoint: str = field(repr=False)
    p256dh: str = field(repr=False)
    auth: str = field(repr=False)

    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, kw_only=True)
class EmailToken:
    """The link of an email, which proves that the owner of the address opened it: used once, then deleted."""

    id: uuid.UUID
    purpose: EmailTokenPurpose
    email: str = field(repr=False)
    # The account the link changes: None for a registration, which has none yet, and for a reset, found by its address
    user_id: uuid.UUID | None = None
    # The language of the account a registration creates: None for the other links, whose account has its own
    locale: Locale | None = None
    # The hash, never the secret: a copy of the table opens no link
    token_hash: str = field(repr=False)
    expires_at: datetime

    created_at: datetime
    updated_at: datetime

    def is_expired(self) -> bool:
        return datetime.now(UTC) >= self.expires_at
