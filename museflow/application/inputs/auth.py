from typing import Self

from pydantic import AwareDatetime
from pydantic import Field
from pydantic import model_validator

from museflow.application.inputs.base import BaseInput


class OAuthProviderUserTokenCreateInput(BaseInput):
    token_type: str = Field(..., max_length=512)
    token_access: str = Field(repr=False)
    token_refresh: str = Field(repr=False)
    token_expires_at: AwareDatetime


class OAuthProviderUserTokenUpdateInput(BaseInput):
    token_type: str | None = Field(None, max_length=512)
    token_access: str | None = Field(None, repr=False)
    token_refresh: str | None = Field(None, repr=False)
    token_expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_one_field_set(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update")
        return self
