from abc import ABC
from abc import abstractmethod

from museflow.domain.value_objects.auth import OAuthProviderTokenPayload


class ProviderOAuthPort(ABC):
    """The OAuth endpoints of a music provider; stateless, the tokens are saved by the caller."""

    @abstractmethod
    def get_authorization_url(self, state: str) -> str:
        """Returns the URL of the provider's consent page, carrying the state the callback brings back."""
        ...

    @abstractmethod
    async def exchange_code_for_token(self, code: str) -> OAuthProviderTokenPayload:
        """Exchanges the code the callback received for the user's tokens."""
        ...

    @abstractmethod
    async def refresh_access_token(self, refresh_token: str) -> OAuthProviderTokenPayload:
        """Returns a new access token for the refresh token."""
        ...

    @abstractmethod
    async def close(self) -> None:
        """Closes the client and its connections."""
        ...
