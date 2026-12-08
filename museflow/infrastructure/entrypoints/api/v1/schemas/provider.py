from typing import Final

from pydantic import BaseModel
from pydantic import Field

# OAuth sets no length to a code: far above the few hundred characters a provider sends
_OAUTH_CODE_MAX_LENGTH: Final[int] = 2_048
# Longer than any state the API sends
_OAUTH_STATE_MAX_LENGTH: Final[int] = 128


class ProviderConnectResponse(BaseModel):
    authorization_url: str


class ProviderConnectCompleteRequest(BaseModel):
    # What the provider appended to the redirect URI, which the client reads back
    code: str = Field(max_length=_OAUTH_CODE_MAX_LENGTH)
    state: str = Field(max_length=_OAUTH_STATE_MAX_LENGTH)
