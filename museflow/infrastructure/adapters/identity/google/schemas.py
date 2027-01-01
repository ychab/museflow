from typing import Annotated

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from museflow.application.inputs.user import Email
from museflow.domain.const import USER_IDENTITY_SUBJECT_MAX_LENGTH


class GoogleToken(BaseModel):
    """The answer of the token endpoint. Its access token is left out: nothing is asked to Google after the login."""

    model_config = ConfigDict(hide_input_in_errors=True)

    id_token: str = Field(max_length=16_384, repr=False)


class GoogleIdTokenClaims(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    sub: Annotated[str, Field(min_length=1, max_length=USER_IDENTITY_SUBJECT_MAX_LENGTH, repr=False)]
    email: Email = Field(repr=False)
    email_verified: bool = False
    # The organization whose Google Workspace hosts the account: absent for any other one
    hd: Annotated[str, Field(max_length=255)] | None = None
    nonce: str = Field(repr=False)
