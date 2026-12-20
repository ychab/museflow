import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta


@dataclass(frozen=True, kw_only=True)
class AccessTokenClaims:
    """What a valid access token says: whose it is, and the session that issued it."""

    user_id: uuid.UUID
    session_id: uuid.UUID


@dataclass(frozen=True, kw_only=True)
class UserSessionTokens:
    """The tokens a login or a refresh hands the client: a short access token, and the refresh token renewing it."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    # How long the access token stays valid
    expires_in: timedelta
