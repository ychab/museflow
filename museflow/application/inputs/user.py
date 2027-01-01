from dataclasses import dataclass
from dataclasses import field
from typing import Annotated
from typing import Self

from pydantic import AfterValidator
from pydantic import BeforeValidator
from pydantic import ConfigDict
from pydantic import EmailStr
from pydantic import Field
from pydantic import model_validator

from pydantic_core import PydanticCustomError

from museflow.application.inputs.base import BaseInput
from museflow.application.types import Storable
from museflow.domain.const import CLIENT_SETTING_KEY_MAX_LENGTH
from museflow.domain.const import CLIENT_SETTING_VALUE_MAX_LENGTH
from museflow.domain.const import CLIENT_SETTINGS_MAX
from museflow.domain.enums import Locale
from museflow.domain.utils.text import normalize_email


def _check_client_settings_count(value: object) -> object:
    if isinstance(value, dict) and len(value) > CLIENT_SETTINGS_MAX:
        raise PydanticCustomError("too_long", f"Client settings should be {CLIENT_SETTINGS_MAX} at most")
    return value


# Stored as normalized: the unique index and the lookups then ignore the case
Email = Annotated[EmailStr, AfterValidator(normalize_email)]
Password = Annotated[str, Field(min_length=8, max_length=100)]
ClientSettingKey = Annotated[str, Field(min_length=1, max_length=CLIENT_SETTING_KEY_MAX_LENGTH), Storable]
ClientSettingValue = Annotated[str, Field(max_length=CLIENT_SETTING_VALUE_MAX_LENGTH), Storable]
# Merged with the account's: a key left out is kept, None removes one
ClientSettingsPatch = Annotated[
    dict[ClientSettingKey, ClientSettingValue | None],
    Field(max_length=CLIENT_SETTINGS_MAX),
    # Last, so before the entries: Pydantic checks them all first, and a huge object would get an error for each
    BeforeValidator(_check_client_settings_count),
]


class UserCreateInput(BaseInput):
    # A refused value stays out of the error: it may be a password
    model_config = ConfigDict(hide_input_in_errors=True)

    email: Email = Field(repr=False)
    # None: an account opened with Google
    password: Password | None = Field(default=None, repr=False)
    locale: Locale = Locale.EN


class UserUpdateInput(BaseInput):
    # A refused value stays out of the error: it may be a password
    model_config = ConfigDict(hide_input_in_errors=True)

    email: Email | None = Field(default=None, repr=False)
    password: str | None = Field(default=None, min_length=8, max_length=100, repr=False)
    locale: Locale | None = None
    client_settings: ClientSettingsPatch | None = None

    @model_validator(mode="after")
    def validate_payload(self) -> Self:
        # The fields of this schema: one that extends it may add others, which update nothing
        if not self.model_fields_set & UserUpdateInput.model_fields.keys():
            raise ValueError("At least one field must be provided for update")

        protected_fields = {"email", "password", "locale", "client_settings"}
        for name in protected_fields:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"The field '{name}' cannot be set to None")

        return self


@dataclass(frozen=True, kw_only=True)
class UserPushSubscriptionSetInput:
    """Where a browser's push service reaches a device, and the keys that encrypt what is sent to it."""

    # Out of the repr: whoever holds them can address the device
    endpoint: str = field(repr=False)
    p256dh: str = field(repr=False)
    auth: str = field(repr=False)
