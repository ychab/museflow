from dataclasses import dataclass
from dataclasses import field


@dataclass(frozen=True, kw_only=True)
class ExternalIdentity:
    """Who an identity provider (Google) says is logging in."""

    issuer: str
    # The key of the identity: unlike the email, it never changes
    subject: str = field(repr=False)
    email: str = field(repr=False)
    # Whether the provider hosts the address. Otherwise it only checked it once, and its owner may have changed since
    is_email_authoritative: bool
