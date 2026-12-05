from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, kw_only=True)
class OAuthProviderTokenPayload:
    token_type: str
    access_token: str
    refresh_token: str
    expires_at: datetime
