import logging
from typing import Final

import httpx
from httpx import codes

from pydantic import HttpUrl
from pydantic import SecretStr
from pydantic import ValidationError

import jwt

from museflow.application.ports.identity import IdentityProviderPort
from museflow.domain.exceptions import IdentityCodeInvalidError
from museflow.domain.exceptions import IdentityProviderUnavailableError
from museflow.domain.value_objects.user import ExternalIdentity
from museflow.infrastructure.adapters.identity.google.mappers import GOOGLE_ISSUER
from museflow.infrastructure.adapters.identity.google.mappers import to_external_identity
from museflow.infrastructure.adapters.identity.google.schemas import GoogleIdTokenClaims
from museflow.infrastructure.adapters.identity.google.schemas import GoogleToken
from museflow.infrastructure.utils.text import to_storable

logger = logging.getLogger(__name__)


class GoogleIdentityProvider(IdentityProviderPort):
    """Google's OpenID Connect. A client per login: they are rare, a pool would idle. Never retried: a code is used
    once, and the user waits."""

    _ISSUERS: Final[tuple[str, ...]] = (GOOGLE_ISSUER, "accounts.google.com")

    def __init__(self, *, client_id: str, client_secret: SecretStr, token_endpoint: HttpUrl, timeout: float) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._token_endpoint = token_endpoint
        self._timeout = timeout

    async def exchange_code(self, code: str, code_verifier: str, nonce: str, redirect_uri: str) -> ExternalIdentity:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    str(self._token_endpoint),
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "code_verifier": code_verifier,
                        "redirect_uri": redirect_uri,
                        "client_id": self._client_id,
                        "client_secret": self._client_secret.get_secret_value(),
                    },
                )
        except httpx.RequestError as e:
            logger.warning(f"Google login failed: {type(e).__name__}")
            raise IdentityProviderUnavailableError() from e

        # The code is wrong, expired or used, or the verifier is another browser's
        if response.status_code == codes.BAD_REQUEST and b"invalid_grant" in response.content:
            raise IdentityCodeInvalidError()

        if not response.is_success:
            # The start of Google's answer tells a wrong setting (the secret, the redirect URI) from an outage
            logger.error(f"Google login failed: HTTP {response.status_code} {response.text[:200]!r}")
            raise IdentityProviderUnavailableError()

        try:
            token_dto = GoogleToken.model_validate_json(response.content)
            # The signature is not checked: the token comes from Google itself over HTTPS, not through the browser
            # (OpenID Connect Core, 3.1.3.7). Without it PyJWT skips every other check, unless each is asked for
            claims = jwt.decode(
                token_dto.id_token,
                audience=self._client_id,
                issuer=self._ISSUERS,
                options={
                    "verify_signature": False,
                    "verify_exp": True,
                    "verify_aud": True,
                    "verify_iss": True,
                    "require": ["exp", "aud", "iss"],
                },
            )

            claims_dto = GoogleIdTokenClaims.model_validate(to_storable(claims))
        except (ValidationError, jwt.InvalidTokenError) as e:
            logger.warning(f"Google login refused, its ID token is invalid: {type(e).__name__}")
            raise IdentityCodeInvalidError() from e

        if claims_dto.nonce != nonce:
            logger.warning("Google login refused: its ID token was made for another login")
            raise IdentityCodeInvalidError()

        return to_external_identity(claims_dto)
