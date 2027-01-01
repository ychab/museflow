from typing import Final

from museflow.domain.value_objects.user import ExternalIdentity
from museflow.infrastructure.adapters.identity.google.schemas import GoogleIdTokenClaims

# A constant rather than the claim: Google writes it with or without its scheme, and it is half of the stored key
GOOGLE_ISSUER: Final[str] = "https://accounts.google.com"


def to_external_identity(claims_dto: GoogleIdTokenClaims) -> ExternalIdentity:
    # Google's own rule: https://developers.google.com/identity/gsi/web/guides/verify-google-id-token
    is_hosted = claims_dto.email.endswith("@gmail.com") or bool(claims_dto.hd)

    return ExternalIdentity(
        issuer=GOOGLE_ISSUER,
        subject=claims_dto.sub,
        email=claims_dto.email,
        is_email_authoritative=claims_dto.email_verified and is_hosted,
    )
