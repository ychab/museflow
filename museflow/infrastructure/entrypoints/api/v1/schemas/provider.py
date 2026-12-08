from pydantic import BaseModel
from pydantic import Field

from museflow.infrastructure.entrypoints.api.const import OAUTH_CODE_MAX_LENGTH
from museflow.infrastructure.entrypoints.api.const import OAUTH_STATE_MAX_LENGTH


class ProviderConnectResponse(BaseModel):
    authorization_url: str


class ProviderConnectCompleteRequest(BaseModel):
    # What the provider appended to the redirect URI, which the client reads back
    code: str = Field(max_length=OAUTH_CODE_MAX_LENGTH)
    state: str = Field(max_length=OAUTH_STATE_MAX_LENGTH)
