import asyncio
import hashlib
import hmac
import random
import secrets
import string
import uuid
from collections.abc import Sequence
from concurrent.futures import Executor
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from functools import cache
from typing import Final

from pydantic import SecretStr

import jwt
from argon2 import PasswordHasher as Argon2Hasher
from argon2.exceptions import Argon2Error
from argon2.exceptions import InvalidHashError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from museflow.application.outputs.security import AccessTokenClaims
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import EmailTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.security import StateTokenGeneratorPort
from museflow.application.ports.security import TokenCipherPort
from museflow.domain.enums import EmailTokenPurpose
from museflow.domain.exceptions import TokenDecryptionError
from museflow.infrastructure.config.settings.app import app_settings


class Argon2PasswordHasher(PasswordHasherPort):
    """An implementation of the `PasswordHasherPort` using the Argon2 algorithm, from the `argon2-cffi` library.

    Each hash takes tens of milliseconds of CPU and tens of MiB of memory, on purpose: it runs in the executor the
    process gives, never in the event loop, whose other requests would wait. A small executor caps the memory a flood
    of logins takes: the extra hashes queue.
    """

    def __init__(self, executor: Executor) -> None:
        self._ph = Argon2Hasher()
        self._executor = executor

    async def hash(self, password: str) -> str:
        return await asyncio.get_running_loop().run_in_executor(self._executor, self._ph.hash, password)

    async def verify(self, plain_password: str, hashed_password: str) -> bool:
        return await asyncio.get_running_loop().run_in_executor(
            self._executor, self._verify, plain_password, hashed_password
        )

    async def verify_simulate(self, plain_password: str) -> None:
        await asyncio.get_running_loop().run_in_executor(self._executor, self._verify_simulate, plain_password)

    def _verify(self, plain_password: str, hashed_password: str) -> bool:
        try:
            return self._ph.verify(hashed_password, plain_password)
        except Argon2Error, InvalidHashError:
            return False

    def _verify_simulate(self, plain_password: str) -> None:
        # In the executor too: the first call of the process hashes the dummy password
        self._verify(plain_password, _get_dummy_hash())


class JwtAccessTokenManager(AccessTokenManagerPort):
    """An implementation of the `AccessTokenManagerPort` using JSON Web Tokens (JWT), from the `PyJWT` library.

    The current key signs; the former ones only verify, so that the key changes without logging anyone out. Each token
    names its key in the `kid` header: computed from the key, never configured. A token whose `kid` names none of the
    keys is refused before any signature is checked.
    """

    _KEY_ID_LENGTH: Final[int] = 16
    _KEY_ID_INFO: Final[bytes] = b"museflow jwt key id"

    def __init__(self, key: SecretStr, fallback_keys: Sequence[SecretStr] = ()) -> None:
        self._signing_key_id = self._key_id(key)
        self._keys = {self._key_id(secret): secret.get_secret_value() for secret in (key, *fallback_keys)}

    @property
    def lifetime(self) -> timedelta:
        return timedelta(minutes=app_settings.JWT_EXPIRE_MINUTES)

    def create(self, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        now = datetime.now(UTC)
        claims = {"sub": str(user_id), "sid": str(session_id), "iat": now, "exp": now + self.lifetime}

        return jwt.encode(
            claims,
            self._keys[self._signing_key_id],
            algorithm=app_settings.JWT_ALGORITHM,
            headers={"kid": self._signing_key_id},
        )

    def decode(self, token: str) -> AccessTokenClaims:
        key = self._keys.get(jwt.get_unverified_header(token).get("kid", ""))
        if key is None:
            raise jwt.InvalidTokenError("The token names no known signing key")

        claims = jwt.decode(
            token,
            key,
            algorithms=[app_settings.JWT_ALGORITHM],
            options={"require": ["exp", "sub", "sid"]},
        )

        # Signed by us, so well formed unless the key leaked: checked all the same, as a 401 rather than a 500
        try:
            return AccessTokenClaims(user_id=uuid.UUID(str(claims["sub"])), session_id=uuid.UUID(str(claims["sid"])))
        except ValueError as e:
            raise jwt.InvalidTokenError("The token names no valid user or session") from e

    @classmethod
    def _key_id(cls, secret: SecretStr) -> str:
        # An HMAC keyed by the key itself, not its hash: the id tells nothing about the key, not even that two
        # deployments share one
        return hmac.new(secret.get_secret_value().encode(), cls._KEY_ID_INFO, hashlib.sha256).hexdigest()[
            : cls._KEY_ID_LENGTH
        ]


class Sha256SecretTokens:
    """The secrets of the refresh tokens and of the email links: 32 random bytes from `secrets`, hashed with SHA-256.

    No salt nor slow hash, unlike a password: a secret of 256 random bits can't be guessed, from its hash or otherwise.
    """

    _SECRET_BYTES: Final[int] = 32

    def generate(self) -> str:
        return secrets.token_urlsafe(self._SECRET_BYTES)

    def hash(self, secret: str) -> str:
        return hashlib.sha256(secret.encode()).hexdigest()


class Sha256RefreshTokenManager(Sha256SecretTokens, RefreshTokenManagerPort):
    @property
    def lifetime(self) -> timedelta:
        return timedelta(days=app_settings.SESSION_EXPIRE_DAYS)


class Sha256EmailTokenManager(Sha256SecretTokens, EmailTokenManagerPort):
    def lifetime(self, purpose: EmailTokenPurpose) -> timedelta:
        lifetimes = {
            EmailTokenPurpose.REGISTRATION: timedelta(hours=app_settings.REGISTRATION_LINK_EXPIRE_HOURS),
            EmailTokenPurpose.PASSWORD_RESET: timedelta(minutes=app_settings.PASSWORD_RESET_LINK_EXPIRE_MINUTES),
            EmailTokenPurpose.EMAIL_CHANGE: timedelta(hours=app_settings.EMAIL_CHANGE_LINK_EXPIRE_HOURS),
        }
        return lifetimes[purpose]


class AesSivTokenCipher(TokenCipherPort):
    """An implementation of `TokenCipherPort` using AES-SIV (RFC 5297), from the `cryptography` library.

    SIV derives its IV from the value and the context instead of drawing it at random: the encryption is
    deterministic, as the port requires, and stays authenticated (an altered value fails to decrypt). Equal values in
    one context give equal bytes, which reveals nothing here: the tokens are random and each row has its own context.

    Decryption tries the current key, then the former ones (as `MultiFernet` does): a wrong key fails the
    authentication, so it never gives a wrong value, and the stored bytes need no key id.
    """

    # AES-256-SIV takes two AES-256 keys: 64 bytes
    _KEY_LENGTH: Final[int] = 64
    _KEY_INFO: Final[bytes] = b"museflow provider token encryption"

    def __init__(self, key: SecretStr, fallback_keys: Sequence[SecretStr] = ()) -> None:
        # The current key first: it encrypts, and is tried first to decrypt
        self._aes_sivs = [AESSIV(self._derive_key(secret)) for secret in (key, *fallback_keys)]

    def encrypt(self, plaintext: str, context: str) -> bytes:
        return self._aes_sivs[0].encrypt(plaintext.encode(), [context.encode()])

    def encrypt_with_each_key(self, plaintext: str, context: str) -> list[bytes]:
        return [aes_siv.encrypt(plaintext.encode(), [context.encode()]) for aes_siv in self._aes_sivs]

    def decrypt(self, ciphertext: bytes, context: str) -> str:
        for aes_siv in self._aes_sivs:
            try:
                plaintext = aes_siv.decrypt(ciphertext, [context.encode()])
            except InvalidTag:
                continue
            return plaintext.decode()

        raise TokenDecryptionError("The token was altered, or encrypted with none of the keys or for another context")

    @classmethod
    def _derive_key(cls, secret: SecretStr) -> bytes:
        # HKDF turns a secret of the settings (any string of 32+ characters) into a key of the length AES-SIV needs
        return HKDF(algorithm=SHA256(), length=cls._KEY_LENGTH, salt=None, info=cls._KEY_INFO).derive(
            secret.get_secret_value().encode()
        )


class SystemStateTokenGenerator(StateTokenGeneratorPort):
    """An implementation of `StateTokenGeneratorPort` using `random.SystemRandom`.

    This class generates cryptographically secure random strings suitable for use as
    state tokens in OAuth flows.
    """

    UNICODE_ASCII_CHARACTER_SET: Final[str] = string.ascii_letters + string.digits

    def generate(self, length: int = 30) -> str:
        rand = random.SystemRandom()
        return "".join(rand.choice(self.UNICODE_ASCII_CHARACTER_SET) for _ in range(length))


@cache
def _get_dummy_hash() -> str:
    # Hashed once per process: the hasher is created per request, and a request must only pay for the verification.
    return Argon2Hasher().hash(secrets.token_urlsafe())
