from abc import ABC
from abc import abstractmethod

from museflow.domain.value_objects.user import ExternalIdentity


class IdentityProviderPort(ABC):
    """Logs a user in with the account they have elsewhere (OpenID Connect, the authorization code flow)."""

    @abstractmethod
    async def exchange_code(self, code: str, code_verifier: str, nonce: str, redirect_uri: str) -> ExternalIdentity:
        """Exchanges the code the client's page received for the identity of the user.

        Args:
            code_verifier: The PKCE secret of the browser that started the login: a code stolen from it is useless.
            nonce: Drawn by that browser too: the answer must carry it, or it was made for another login.
            redirect_uri: The one the login started with.

        Raises:
            IdentityCodeInvalidError: If the code is refused, or the answer is not for this login.
            IdentityProviderUnavailableError: If the provider can't answer.
        """
        ...
