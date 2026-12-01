import asyncio
import uuid

import pytest

from museflow.application.outputs.security import AccessTokenClaims
from museflow.application.ports.security import AccessTokenManagerPort
from museflow.application.ports.security import PasswordHasherPort
from museflow.application.ports.security import RefreshTokenManagerPort
from museflow.application.ports.security import StateTokenGeneratorPort
from museflow.application.ports.security import TokenCipherPort
from museflow.domain.exceptions import TokenDecryptionError


class TestArgon2PasswordHasher:
    async def test__verify__nominal(self, password_hasher: PasswordHasherPort) -> None:
        password = "testtest"
        hashed_password = await password_hasher.hash(password)
        assert await password_hasher.verify(password, hashed_password) is True

    async def test__verify__wrong(self, password_hasher: PasswordHasherPort) -> None:
        hashed_password = await password_hasher.hash("blahblah")
        assert await password_hasher.verify("testtest", hashed_password) is False

    async def test__verify__event_loop_free(self, password_hasher: PasswordHasherPort) -> None:
        hashed_password = await password_hasher.hash("testtest")

        verify = asyncio.create_task(password_hasher.verify("testtest", hashed_password))
        loop_turns = 0
        while not verify.done():
            await asyncio.sleep(0)
            loop_turns += 1

        assert await verify is True
        # A hash run in the event loop would end within the first turn: no other request would be served meanwhile
        assert loop_turns > 1


class TestJwtAccessTokenManager:
    def test__decode__nominal(self, access_token_manager: AccessTokenManagerPort) -> None:
        user_id, session_id = uuid.uuid4(), uuid.uuid4()
        token = access_token_manager.create(user_id=user_id, session_id=session_id)

        claims = access_token_manager.decode(token)
        assert claims == AccessTokenClaims(user_id=user_id, session_id=session_id)


class TestSha256RefreshTokenManager:
    def test__hash__same_secret(self, refresh_token_manager: RefreshTokenManagerPort) -> None:
        secret = refresh_token_manager.generate()

        assert refresh_token_manager.hash(secret) == refresh_token_manager.hash(secret)
        assert refresh_token_manager.hash(secret) != refresh_token_manager.hash(refresh_token_manager.generate())


class TestAesSivTokenCipher:
    def test__encrypt__deterministic(self, token_cipher: TokenCipherPort) -> None:
        # The compare-and-swap of the token refresh compares encrypted bytes: equal tokens must give equal bytes
        assert token_cipher.encrypt("token", context="row:column") == token_cipher.encrypt(
            "token", context="row:column"
        )

    def test__decrypt__other_context(self, token_cipher: TokenCipherPort) -> None:
        ciphertext = token_cipher.encrypt("token", context="row:column")

        with pytest.raises(TokenDecryptionError):
            token_cipher.decrypt(ciphertext, context="other-row:column")


class TestSystemStateTokenGenerator:
    @pytest.mark.parametrize("length", [30, 50])
    def test__generate__nominal(self, state_token_generator: StateTokenGeneratorPort, length: int) -> None:
        token = state_token_generator.generate(length=length)
        assert len(token) == length
