import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from museflow.domain.const import OAUTH_STATE_TTL_SECONDS
from museflow.domain.enums import MusicProvider


@dataclass(frozen=True, kw_only=True)
class OAuthProviderState:
    """The state of an OAuth flow: the callback that brings it back is matched to its user and provider."""

    id: int

    user_id: uuid.UUID
    provider: MusicProvider
    state: str = field(repr=False)

    created_at: datetime
    updated_at: datetime

    def is_expired(self) -> bool:
        # `updated_at` rather than `created_at`: a new flow replaces the state of the previous one in the same row.
        return datetime.now(UTC) >= self.updated_at + timedelta(seconds=OAUTH_STATE_TTL_SECONDS)


@dataclass(frozen=True, kw_only=True)
class OAuthProviderUserToken:
    id: int
    user_id: uuid.UUID
    provider: MusicProvider

    token_type: str
    token_access: str = field(repr=False)
    token_refresh: str = field(repr=False)
    token_expires_at: datetime

    def is_expired(self, buffer_seconds: int = 60) -> bool:
        # Expired a little early, so that a token is refreshed before a call finds it dead
        return datetime.now(UTC) >= self.token_expires_at - timedelta(seconds=buffer_seconds)
