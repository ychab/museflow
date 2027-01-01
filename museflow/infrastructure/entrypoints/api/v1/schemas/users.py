import base64
import uuid
from datetime import datetime
from typing import Annotated
from typing import Any
from typing import Final
from typing import Self

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import EmailStr
from pydantic import Field
from pydantic import ValidationInfo
from pydantic import field_validator
from pydantic import model_validator

from cryptography.hazmat.primitives.asymmetric import ec

from museflow.application.inputs.user import ClientSettingsPatch
from museflow.application.inputs.user import Email
from museflow.application.inputs.user import Password
from museflow.application.outputs.security import UserSessionTokens
from museflow.application.types import Storable
from museflow.domain.const import PUSH_AUTH_LENGTH
from museflow.domain.const import PUSH_ENDPOINT_MAX_LENGTH
from museflow.domain.const import PUSH_P256DH_LENGTH
from museflow.domain.entities.user import User
from museflow.domain.enums import Locale
from museflow.domain.enums import MusicProvider
from museflow.domain.value_objects.auth import ProviderConnection

# Typed again: an access token alone must not change what logs in to the account, nor delete it. As long as a password
# at most, so that a huge one costs no more to hash.
CurrentPassword = Annotated[str, Field(min_length=1, max_length=100)]

# What a client draws or Google gives: printable ASCII, without a space
VisibleAscii = Annotated[str, Field(pattern=r"^[\x21-\x7e]+$")]

# The default of a field that may be left out, never sent as null: its type stays without None, so that null is refused
# and the contract doesn't offer it. Never read: the mapper takes only the fields sent
LEFT_OUT: Final[Any] = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    locale: Locale = Field(description="The language of the user's emails and of the prose the LLM writes for them")
    client_settings: dict[str, str] = Field(
        description="The clients' own settings, shared by all of them: ignore a key or a value you don't know"
    )
    is_active: bool


class ProviderConnectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: MusicProvider
    connected_at: datetime = Field(description="The last time the user connected it")


class CurrentUserResponse(UserResponse):
    has_password: bool = Field(
        description=(
            "False for an account opened with Google: it sets a password through the reset link before it changes its "
            "email or is deleted"
        )
    )
    providers: list[ProviderConnectionResponse] = Field(
        description="The providers the user connected: a job that calls another one is refused"
    )

    @classmethod
    def from_user(cls, user: User, connections: list[ProviderConnection]) -> Self:
        return cls(
            **UserResponse.model_validate(user).model_dump(),
            has_password=user.has_password,
            providers=[ProviderConnectionResponse.model_validate(connection) for connection in connections],
        )


class TokenResponse(BaseModel):
    access_token: str
    # Sent once to /users/token/refresh, which answers a new one: keep only the latest
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int = Field(description="Seconds the access token stays valid")

    @classmethod
    def from_tokens(cls, tokens: UserSessionTokens) -> Self:
        return cls(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            expires_in=int(tokens.expires_in.total_seconds()),
        )


class UserWithToken(TokenResponse):
    user: UserResponse

    @classmethod
    def from_user_tokens(cls, user: UserResponse, tokens: UserSessionTokens) -> Self:
        return cls(
            user=user,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            expires_in=int(tokens.expires_in.total_seconds()),
        )


class UserRegisterRequest(BaseModel):
    email: Email
    locale: Locale = Field(description="The language of the account, its confirmation email included")


class UserUpdateRequest(BaseModel):
    """The fields to change: one left out is kept."""

    locale: Locale = LEFT_OUT
    client_settings: ClientSettingsPatch = Field(
        default=LEFT_OUT,
        description=(
            "Merged with those of the account: a key left out is kept, `null` removes one. Never change what a key "
            "means, add another: an older client may still read it. What belongs to one device (its push permission) "
            "stays on it."
        ),
    )

    @model_validator(mode="after")
    def _check_not_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update")
        return self


class UserRegisterConfirmRequest(BaseModel):
    # Longer than any secret the API sends: a bigger one is refused before it is hashed
    token: str = Field(min_length=1, max_length=128, description="The secret of the link the email holds")
    password: Password


class UserLoginRequest(BaseModel):
    """The form of the OAuth2 password flow, which names the email `username`."""

    # Not an `Email`: a malformed address is a wrong credential, answered as an unknown account. Longer than any
    # address stored: a bigger one is refused before the rate limiter counts it
    username: Annotated[str, Field(min_length=1, max_length=255, description="The account's email"), Storable]
    password: CurrentPassword


class UserGoogleLoginRequest(BaseModel):
    """The end of a login with Google, which the client's page started with a `state`, a `nonce` and a PKCE challenge.
    The page checks the `state` Google sends back itself, before this request."""

    code: VisibleAscii = Field(max_length=2_048, repr=False, description="The code Google sent the browser back with")
    code_verifier: str = Field(
        pattern=r"^[A-Za-z0-9._~-]{43,128}$",
        repr=False,
        description="The secret whose SHA-256 was the `code_challenge` (PKCE, `S256`)",
    )
    nonce: VisibleAscii = Field(
        min_length=16, max_length=128, repr=False, description="The `nonce` sent to Google, random"
    )
    redirect_uri: VisibleAscii = Field(
        max_length=2_048, description="The `redirect_uri` sent to Google, registered with it"
    )
    locale: Locale = Field(description="The language of the account, if this login creates it")


class TokenRefreshRequest(BaseModel):
    # Longer than any token the API issues: a bigger one is refused before it is parsed
    refresh_token: str = Field(min_length=1, max_length=128)


class UserEmailChangeRequest(BaseModel):
    new_email: Email
    current_password: CurrentPassword


class UserEmailChangeConfirmRequest(BaseModel):
    # Longer than any secret the API sends: a bigger one is refused before it is hashed
    token: str = Field(min_length=1, max_length=128, description="The secret of the link the email holds")


class UserPasswordUpdateRequest(BaseModel):
    current_password: CurrentPassword
    new_password: Password

    @field_validator("new_password")
    @classmethod
    def _check_changed(cls, value: str, info: ValidationInfo) -> str:
        # On the field rather than the model, so that a client shows the error under it. The current one is checked
        # against the account next: comparing the two needs no hash.
        if value == info.data.get("current_password"):
            raise ValueError("The new password is the current one")
        return value


class UserPasswordResetRequest(BaseModel):
    email: Email


class UserPasswordResetConfirmRequest(BaseModel):
    # Longer than any secret the API sends: a bigger one is refused before it is hashed
    token: str = Field(min_length=1, max_length=128, description="The secret of the link the email holds")
    new_password: Password


class UserDeleteRequest(BaseModel):
    current_password: CurrentPassword


class PushPublicKeyResponse(BaseModel):
    public_key: str = Field(
        description="The VAPID public key a browser subscribes with (`applicationServerKey`), in base64url"
    )


class UserPushSubscriptionKeysRequest(BaseModel):
    # Out of the repr, as the endpoint: whoever holds them can address the device
    p256dh: str = Field(
        pattern=rf"^[A-Za-z0-9_-]{{{PUSH_P256DH_LENGTH}}}$",
        repr=False,
        description="The device's public key: an uncompressed point of the P-256 curve, in unpadded base64url",
    )
    auth: str = Field(
        pattern=rf"^[A-Za-z0-9_-]{{{PUSH_AUTH_LENGTH}}}$",
        repr=False,
        description="The device's secret: 16 bytes, in unpadded base64url",
    )

    @field_validator("p256dh")
    @classmethod
    def _check_on_curve(cls, value: str) -> str:
        # Now rather than at the first push, when no client is there to read the error
        try:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), base64.urlsafe_b64decode(f"{value}="))
        except ValueError as e:
            raise ValueError("Not a point of the P-256 curve") from e
        return value


class UserPushSubscriptionSetRequest(BaseModel):
    """What the browser gives: the JSON of its `PushSubscription`, whose other fields are ignored."""

    endpoint: Annotated[
        str,
        Field(
            min_length=1,
            max_length=PUSH_ENDPOINT_MAX_LENGTH,
            repr=False,
            description="The address of the device at its browser's push service",
        ),
        Storable,
    ]
    keys: UserPushSubscriptionKeysRequest
