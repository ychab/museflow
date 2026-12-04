import uuid
from abc import ABC
from abc import abstractmethod
from datetime import datetime

from pydantic import EmailStr

from museflow.application.inputs.user import UserCreateInput
from museflow.application.inputs.user import UserUpdateInput
from museflow.domain.entities.user import EmailToken
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserSession
from museflow.domain.enums import EmailTokenPurpose


class UserRepository(ABC):
    """A repository for managing `User` entities.

    This repository provides a comprehensive interface for all CRUD (Create, Read,
    Update, Delete) operations related to users.
    """

    @abstractmethod
    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        """Retrieves a user by their unique ID.

        Args:
            user_id: The UUID of the user to retrieve.

        Returns:
            The `User` entity if found, otherwise None.
        """
        ...

    @abstractmethod
    async def get_by_email(self, email: EmailStr) -> User | None:
        """Retrieves a user by their unique email address.

        Args:
            email: The email address of the user to retrieve.

        Returns:
            The `User` entity if found, otherwise None.
        """
        ...

    @abstractmethod
    async def create(self, user_in: UserCreateInput, hashed_password: str) -> User:
        """Creates a new user in the database.

        Args:
            user_in: A schema object containing the user's details (e.g., email).
            hashed_password: The user's password, already hashed.

        Returns:
            The newly created `User` entity.

        Raises:
            UserAlreadyExistsError: If the email is already registered.
        """
        ...

    @abstractmethod
    async def update(self, user_id: uuid.UUID, user_in: UserUpdateInput, hashed_password: str | None = None) -> User:
        """Updates an existing user's information.

        Args:
            user_id: The ID of the user to update.
            user_in: A schema object with the fields to be updated.
            hashed_password: An optional new hashed password if the password is being changed.

        Returns:
            The updated `User` entity.

        Raises:
            UserEmailAlreadyExistsError: If the new email is already registered by another user.
        """
        ...

    @abstractmethod
    async def delete(self, user_id: uuid.UUID) -> None:
        """Deletes a user from the database.

        Args:
            user_id: The ID of the user to delete.
        """
        ...


class UserSessionRepository(ABC):
    """A repository for the sessions of the users: one per login, on one device."""

    @abstractmethod
    async def create(self, user_id: uuid.UUID, refresh_token_hash: str, expires_at: datetime) -> UserSession:
        """Opens a session.

        Args:
            user_id: The user who logged in.
            refresh_token_hash: The hash of its first refresh token.
            expires_at: When it ends unless refreshed.

        Returns:
            The new `UserSession`.
        """
        ...

    @abstractmethod
    async def get(self, session_id: uuid.UUID) -> UserSession | None:
        """Retrieves a session, expired or not.

        Args:
            session_id: The ID of the session.

        Returns:
            The `UserSession` if it exists, otherwise None.
        """
        ...

    @abstractmethod
    async def get_user(self, session_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
        """Retrieves the user of a live session, in one query: what each request with an access token checks.

        Args:
            session_id: The ID of the session.
            user_id: The user the session must belong to.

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

        Args:
            session_id: The ID of the session.
            refresh_token_hash: The hash of the token the client sent.
            new_refresh_token_hash: The hash of the token that replaces it.
            expires_at: When the session now ends unless refreshed again.

        Returns:
            The updated `UserSession`, or None if the session doesn't exist, expired, or holds another hash.
        """
        ...

    @abstractmethod
    async def delete(self, session_id: uuid.UUID) -> None:
        """Ends a session: the tokens it issued are refused from then on.

        Args:
            session_id: The ID of the session.
        """
        ...

    @abstractmethod
    async def purge(self, user_id: uuid.UUID, keep_session_id: uuid.UUID | None = None) -> None:
        """Ends the sessions of a user: their tokens are refused from then on.

        Args:
            user_id: The user whose sessions to end.
            keep_session_id: A session to keep, the one asking: the others end. None ends them all.
        """
        ...

    @abstractmethod
    async def delete_expired(self, user_id: uuid.UUID) -> None:
        """Deletes the expired sessions of a user.

        Args:
            user_id: The user whose expired sessions to delete.
        """
        ...


class EmailTokenRepository(ABC):
    """A repository for the links sent by email: one live link per address and purpose."""

    @abstractmethod
    async def upsert(
        self,
        purpose: EmailTokenPurpose,
        email: str,
        token_hash: str,
        expires_at: datetime,
        user_id: uuid.UUID | None = None,
    ) -> None:
        """Saves the link of an address, replacing its previous one for this purpose: the older link no longer opens.

        A link of an account (an email change) replaces the account's previous one instead, whatever its address.

        Args:
            purpose: What the link proves.
            email: The address it was sent to.
            token_hash: The hash of its secret.
            expires_at: When it stops opening.
            user_id: The account the link changes, if any.
        """
        ...

    @abstractmethod
    async def consume(self, purpose: EmailTokenPurpose, token_hash: str) -> EmailToken | None:
        """Deletes a link and returns it, expired or not: of two calls with the same link, only one gets it.

        Args:
            purpose: What the link must prove.
            token_hash: The hash of the secret the client sent.

        Returns:
            The `EmailToken` if one matches, otherwise None.
        """
        ...

    @abstractmethod
    async def delete(self, purpose: EmailTokenPurpose, email: str) -> None:
        """Deletes the live link of an address for this purpose, if it has one: it no longer opens.

        Args:
            purpose: What the link proves.
            email: The address it was sent to.
        """
        ...

    @abstractmethod
    async def purge(self, user_id: uuid.UUID) -> None:
        """Deletes the live links of an account, if it has any: they no longer open.

        Args:
            user_id: The account whose links to delete.
        """
        ...

    @abstractmethod
    async def purge_expired(self) -> int:
        """Deletes the expired links of every address.

        Returns:
            How many were deleted.
        """
        ...
