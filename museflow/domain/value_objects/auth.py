from dataclasses import dataclass
from dataclasses import field
from datetime import datetime

from museflow.domain.enums import MusicProvider


@dataclass(frozen=True, kw_only=True)
class OAuthProviderTokenPayload:
    token_type: str
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, kw_only=True)
class ProviderConnection:
    provider: MusicProvider
    connected_at: datetime  # the last OAuth flow, which a token refresh doesn't move
