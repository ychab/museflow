import uuid
from abc import ABC
from abc import abstractmethod
from datetime import datetime

from pydantic import EmailStr

from museflow.application.inputs.user import UserCreateInput
from museflow.application.inputs.user import UserPushSubscriptionSetInput
from museflow.application.inputs.user import UserUpdateInput
from museflow.domain.entities.user import EmailToken
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserPushSubscription
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.enums import Locale


class UserRepository(ABC):
    @abstractmethod
    async def get_by_id(self, user_id: uuid.UUID) -> User | None: ...

    @abstractmethod
    async def get_by_email(self, email: EmailStr) -> User | None: ...

    @abstractmethod
    async def create(self, user_in: UserCreateInput, hashed_password: str | None) -> User:
        """Creates a new user in the database.

        Args:
            hashed_password: None for an account opened with an identity provider.

        Raises:
            UserAlreadyExistsError: If the email is already registered.
        """
        ...

    @abstractmethod
    async def update(self, user_id: uuid.UUID, user_in: UserUpdateInput, hashed_password: str | None = None) -> User:
        """Updates an existing user's information. The client settings are merged with those stored.

        Raises:
            UserEmailAlreadyExistsError: If the new email is already registered by another user.
        """
        ...

    @abstractmethod
    async def delete(self, user_id: uuid.UUID) -> None: ...


class UserSessionRepository(ABC):
    """The sessions of the users: one per login, on one device."""

    @abstractmethod
    async def create(self, user_id: uuid.UUID, refresh_token_hash: str, expires_at: datetime) -> UserSession: ...

    @abstractmethod
    async def get(self, session_id: uuid.UUID) -> UserSession | None:
        """Retrieves a session, expired or not."""
        ...

    @abstractmethod
    async def get_user(self, session_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
        """Retrieves the user of a live session, in one query: what each request with an access token checks.

        Returns:
            The `User`, active or not, if the session exists, is not expired and belongs to them; otherwise None.
        """
        ...

    @abstractmethod
    async def rotate(
        self,
        session_id: uuid.UUID,
        refresh_token_hash: str,
        new_refresh_token_hash: str,
        expires_at: datetime,
    ) -> UserSession | None:
        """Replaces the refresh token of a live session, if it is still the given one (a compare-and-set), and keeps
        the hash it replaces as the previous one.

        Of two calls with the same token, only one replaces it: the other finds the new hash.

        Returns:
            The updated `UserSession`, or None if the session doesn't exist, expired, or holds another hash.
        """
        ...

    @abstractmethod
    async def delete(self, session_id: uuid.UUID) -> None:
        """Ends a session: the tokens it issued are refused from then on."""
        ...

    @abstractmethod
    async def purge(self, user_id: uuid.UUID, keep_session_id: uuid.UUID | None = None) -> None:
        """Ends the sessions of a user: their tokens are refused from then on.

        Args:
            keep_session_id: A session to keep, the one asking: the others end. None ends them all.
        """
        ...

    @abstractmethod
    async def delete_expired(self, user_id: uuid.UUID) -> None: ...


class UserIdentityRepository(ABC):
    """The accounts the users have at the identity providers: one per user and issuer."""

    @abstractmethod
    async def get_user(self, issuer: str, subject: str) -> User | None:
        """Retrieves the user an identity logs in, active or not."""
        ...

    @abstractmethod
    async def upsert(self, user_id: uuid.UUID, issuer: str, subject: str) -> None:
        """Links an identity to a user, replacing the one they had at this issuer: it no longer logs them in."""
        ...

    @abstractmethod
    async def purge(self, user_id: uuid.UUID) -> None:
        """Unlinks every identity of a user: none logs them in any more."""
        ...


class UserPushSubscriptionRepository(ABC):
    """Where to push the notifications of the users: one device per session at most, which ends with it."""

    @abstractmethod
    async def upsert(self, session_id: uuid.UUID, subscription_in: UserPushSubscriptionSetInput) -> None:
        """Saves the subscription of a session, replacing its previous one, and takes its endpoint from any other
        session, another user's included: a device notifies the last account that logged in on it.

        Raises:
            UserSessionNotFoundError: If the session doesn't exist.
        """
        ...

    @abstractmethod
    async def get_list(self, user_id: uuid.UUID, limit: int) -> list[UserPushSubscription]:
        """Retrieves the subscriptions of a user's live sessions, the last updated first: an expired session keeps its
        own, never notified."""
        ...

    @abstractmethod
    async def delete(self, session_id: uuid.UUID) -> None:
        """Deletes the subscription of a session, if it has one."""
        ...

    @abstractmethod
    async def delete_by_endpoint(self, endpoint: str) -> None:
        """Deletes the subscription at this address, if there is one: a session that replaced it meanwhile keeps the
        new one."""
        ...


class EmailTokenRepository(ABC):
    """The links sent by email: one live link per address and purpose."""

    @abstractmethod
    async def upsert(
        self,
        purpose: EmailTokenPurpose,
        email: str,
        token_hash: str,
        expires_at: datetime,
        user_id: uuid.UUID | None = None,
        locale: Locale | None = None,
    ) -> None:
        """Saves the link of an address, replacing its previous one for this purpose: the older link no longer opens.

        A link of an account (an email change) replaces the account's previous one instead, whatever its address.

        Args:
            locale: The language of the account a registration creates; None for the other links.
        """
        ...

    @abstractmethod
    async def consume(self, purpose: EmailTokenPurpose, token_hash: str) -> EmailToken | None:
        """Deletes a link and returns it, expired or not: of two calls with the same link, only one gets it."""
        ...

    @abstractmethod
    async def delete(self, purpose: EmailTokenPurpose, email: str) -> None:
        """Deletes the live link of an address for this purpose, if it has one: it no longer opens."""
        ...

    @abstractmethod
    async def purge(self, user_id: uuid.UUID) -> None:
        """Deletes the live links of an account, if it has any: they no longer open."""
        ...

    @abstractmethod
    async def purge_expired(self) -> int:
        """Deletes the expired links of every address.

        Returns:
            How many were deleted.
        """
        ...
