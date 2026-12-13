import uuid
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime

from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale


@dataclass(frozen=True, kw_only=True)
class User:
    id: uuid.UUID
    email: str
    hashed_password: str
    locale: Locale = Locale.EN

    is_active: bool = True

    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, kw_only=True)
class UserSession:
    """A login on one device, which its refresh token renews: deleting it ends its tokens."""

    id: uuid.UUID
    user_id: uuid.UUID
    # Of the current refresh token: a used one no longer matches
    refresh_token_hash: str
    # Of the token it replaced: sent again, it reveals a copy. Older ones are only refused: a forged token never ends
    # a session
    previous_refresh_token_hash: str | None = None
    expires_at: datetime

    created_at: datetime
    updated_at: datetime

    def is_expired(self) -> bool:
        return datetime.now(UTC) >= self.expires_at


@dataclass(frozen=True, kw_only=True)
class EmailToken:
    """The link of an email, which proves that the owner of the address opened it: used once, then deleted."""

    id: uuid.UUID
    purpose: EmailTokenPurpose
    email: str
    # The account the link changes: None for a registration, which has none yet, and for a reset, found by its address
    user_id: uuid.UUID | None = None
    # The language of the account a registration creates: None for the other links, whose account has its own
    locale: Locale | None = None
    # The hash, never the secret: a copy of the table opens no link
    token_hash: str
    expires_at: datetime

    created_at: datetime
    updated_at: datetime

    def is_expired(self) -> bool:
        return datetime.now(UTC) >= self.expires_at
