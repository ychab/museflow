from abc import ABC
from abc import abstractmethod
from typing import Any


class PasswordHasherPort(ABC):
    """Interface for hashing and verifying passwords.

    This port abstracts the underlying password hashing mechanism, allowing the
    application to use different hashing algorithms without changing the core
    business logic.
    """

    @abstractmethod
    async def hash(self, password: str) -> str:
        """Hashes a plain text password.

        Args:
            password: The plain text password to hash.

        Returns:
            The hashed password string.
        """
        pass

    @abstractmethod
    async def verify(self, plain_password: str, hashed_password: str) -> bool:
        """Verifies a plain password against a previously hashed password.

        Args:
            plain_password: The plain text password provided by the user.
            hashed_password: The stored hashed password.

        Returns:
            True if the plain password matches the hashed password, False otherwise.
        """
        pass

    @abstractmethod
    async def verify_simulate(self, plain_password: str) -> None:
        """Does the work of `verify` when there is no hashed password to check against.

        An unknown user then takes as long to reject as a wrong password, so the response time doesn't reveal whether
        an account exists.

        Args:
            plain_password: The plain text password provided by the user.
        """
        pass


class AccessTokenManagerPort(ABC):
    """Interface for creating, decoding, and managing access tokens (e.g., JWT).

    This port handles the lifecycle of access tokens used for user authentication
    and authorization within the application.
    """

    @abstractmethod
    def create(self, data: dict[str, Any]) -> str:
        """Creates a signed access token with an embedded payload and expiration.

        Args:
            data: A dictionary containing the claims to be encoded in the token.

        Returns:
            The encoded and signed access token string.
        """
        pass

    @abstractmethod
    def decode(self, token: str) -> dict[str, Any]:
        """Decodes and validates an access token.

        Args:
            token: The access token string to decode.

        Returns:
            A dictionary containing the decoded claims if the token is valid.

        Raises:
            Any exception related to token validation (e.g., expiration, invalid signature).
        """
        pass


class TokenCipherPort(ABC):
    """Interface for encrypting secrets stored at rest (the provider OAuth tokens), and decrypting them back.

    The encryption is deterministic: the same value and context always give the same bytes, so a stored value can be
    compared with an expected one in SQL (the compare-and-swap of the token refresh) without decrypting it.

    It holds a current key, which encrypts, and the former keys of a rotation, which still decrypt: a stored value may
    have been encrypted by any of them until it is encrypted again.
    """

    @abstractmethod
    def encrypt(self, plaintext: str, context: str) -> bytes:
        """Encrypts a value, bound to its context.

        Args:
            plaintext: The value to encrypt.
            context: Where the value belongs (e.g. its row and column), authenticated with it: the bytes only decrypt
                with the same context, so a value copied elsewhere is rejected.

        Returns:
            The bytes encrypted with the current key.
        """
        pass

    @abstractmethod
    def encrypt_with_each_key(self, plaintext: str, context: str) -> list[bytes]:
        """Encrypts a value with the current key, then with each former key.

        What a stored value holding `plaintext` can be equal to, to compare it in SQL during a rotation.

        Args:
            plaintext: The value to encrypt.
            context: As for `encrypt`.

        Returns:
            The encrypted bytes, one per key, the current key first.
        """
        pass

    @abstractmethod
    def decrypt(self, ciphertext: bytes, context: str) -> str:
        """Decrypts a value encrypted with the current key or a former one.

        Args:
            ciphertext: The encrypted bytes.
            context: The context given to `encrypt`.

        Returns:
            The value in clear.

        Raises:
            TokenDecryptionError: If the bytes were altered, encrypted with none of the keys or for another context.
        """
        pass


class StateTokenGeneratorPort(ABC):
    """Interface for generating random state tokens.

    These tokens are typically used in OAuth flows to maintain state between
    redirects and prevent CSRF attacks.
    """

    @abstractmethod
    def generate(self, length: int = 30) -> str:
        """Generates a random string of a specified length.

        Args:
            length: The desired length of the generated string.

        Returns:
            A random string suitable for use as a state token.
        """
        pass
