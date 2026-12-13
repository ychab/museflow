import uuid
from abc import ABC
from abc import abstractmethod

from museflow.application.inputs.auth import OAuthProviderUserTokenCreateInput
from museflow.application.inputs.auth import OAuthProviderUserTokenUpdateInput
from museflow.domain.entities.auth import OAuthProviderState
from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.enums import MusicProvider
from museflow.domain.value_objects.auth import ProviderConnection


class OAuthProviderStateRepository(ABC):
    """The states of the OAuth flows in progress: the callback proves with it that the flow is the user's (CSRF)."""

    @abstractmethod
    async def upsert(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider,
        state: str,
    ) -> tuple[OAuthProviderState, bool]:
        """Saves the state of a new flow, replacing the one of a previous flow; the boolean is True when created."""
        ...

    @abstractmethod
    async def get(self, user_id: uuid.UUID, provider: MusicProvider) -> OAuthProviderState | None:
        """Returns the state of the user's flow with the provider, if one is in progress."""
        ...

    @abstractmethod
    async def consume(self, state: str) -> OAuthProviderState | None:
        """Returns and deletes the state, so that a callback replayed finds none."""
        ...


class OAuthProviderTokenRepository(ABC):
    """The tokens a user granted, which the calls to their provider carry."""

    @abstractmethod
    async def get(self, user_id: uuid.UUID, provider: MusicProvider) -> OAuthProviderUserToken | None:
        """Returns the user's token for the provider, None if they never connected it."""
        ...

    @abstractmethod
    async def get_connections(self, user_id: uuid.UUID) -> list[ProviderConnection]:
        """The providers the user connected, without reading their tokens."""
        ...

    @abstractmethod
    async def upsert(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider,
        auth_token_in: OAuthProviderUserTokenCreateInput,
    ) -> OAuthProviderUserToken:
        """Creates the auth token of a user and provider, or replaces the one already there.

        One statement: two OAuth callbacks of the same user at once can't both create it.
        """
        ...

    @abstractmethod
    async def update(
        self,
        user_id: uuid.UUID,
        provider: MusicProvider,
        auth_token_in: OAuthProviderUserTokenUpdateInput,
        expected_token_access: str,
    ) -> OAuthProviderUserToken | None:
        """Updates the auth token of a user and provider, only if it still holds the expected access token.

        A compare-and-swap for the token refresh: every refresh or reconnect issues a new access token, so a stored
        token whose access token changed was replaced by another session meanwhile, and its newer value is kept.

        Returns:
            None if the stored token no longer holds `expected_token_access`, or is gone.
        """
        ...

    @abstractmethod
    async def delete(self, user_id: uuid.UUID, provider: MusicProvider, expected_token_refresh: str) -> bool:
        """Deletes the auth token of a user and provider, only if it still holds the expected refresh token.

        Used when the provider rejects the refresh token: a token another session refreshed or reconnected
        meanwhile holds another refresh token, and is kept.

        Returns:
            False if the stored token changed meanwhile, or is gone.
        """
        ...

    @abstractmethod
    async def bulk_reencrypt(self) -> int:
        """Encrypts every stored token again with the current encryption key, for all users and providers.

        The step of a key rotation before a former key is dropped. A token none of the keys decrypts is skipped, with
        a warning: dropping a key changes nothing for it.

        Returns:
            The number of tokens encrypted again; those already under the current key are left as they are.
        """
        ...
