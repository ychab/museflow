from typing import Annotated
from typing import Self

from pydantic import AfterValidator
from pydantic import EmailStr
from pydantic import Field
from pydantic import model_validator

from museflow.application.inputs.base import BaseInput
from museflow.domain.utils.text import normalize_email

# Stored as normalized: the unique index and the lookups then ignore the case
Email = Annotated[EmailStr, AfterValidator(normalize_email)]
Password = Annotated[str, Field(min_length=8, max_length=100)]


class UserCreateInput(BaseInput):
    """Schema for creating a new user.

    Requires an email address and a password, with password length constraints.
    """

    email: Email
    password: Password


class UserUpdateInput(BaseInput):
    """Schema for updating an existing user.

    Allows for partial updates of a user's email or password.
    Includes validation to ensure at least one field is provided for update
    and that provided fields are not set to None.
    """

    email: Email | None = None
    password: str | None = Field(default=None, min_length=8, max_length=100)

    @model_validator(mode="after")
    def validate_payload(self) -> Self:
        """Validates that at least one field is provided for update and that
        required fields are not set to None.
        """
        # The fields of this schema: one that extends it may add others, which update nothing
        if not self.model_fields_set & UserUpdateInput.model_fields.keys():
            raise ValueError("At least one field must be provided for update")

        # If those fields are set, then they cannot be None.
        protected_fields = {"email", "password"}
        for field in protected_fields:
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"The field '{field}' cannot be set to None")

        return self
