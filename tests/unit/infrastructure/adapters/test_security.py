import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from unittest import mock

from pydantic import SecretStr

import jwt
import pytest
from argon2 import PasswordHasher as Argon2Hasher

from museflow.application.outputs.security import AccessTokenClaims
from museflow.infrastructure.adapters.security import Argon2PasswordHasher
from museflow.infrastructure.adapters.security import JwtAccessTokenManager
from museflow.infrastructure.config.settings.app import app_settings


class TestArgon2PasswordHasher:
    @pytest.fixture
    def spy_argon2_verify(self) -> Iterator[mock.Mock]:
        with mock.patch.object(Argon2Hasher, "verify", autospec=True, side_effect=Argon2Hasher.verify) as spy:
            yield spy

    @pytest.fixture
    def password_hasher(self) -> Iterator[Argon2PasswordHasher]:
        executor = ThreadPoolExecutor(max_workers=1)
        yield Argon2PasswordHasher(executor)
        executor.shutdown()

    async def test__verify_simulate__same_cost_as_verify(
        self,
        password_hasher: Argon2PasswordHasher,
        spy_argon2_verify: mock.Mock,
    ) -> None:
        await password_hasher.verify_simulate("testtest")

        spy_argon2_verify.assert_called_once()
        _, dummy_hash, password = spy_argon2_verify.call_args.args
        assert password == "testtest"
        assert Argon2Hasher().check_needs_rehash(dummy_hash) is False


class TestJwtAccessTokenManager:
    @pytest.fixture
    def former_key(self) -> SecretStr:
        return SecretStr("former-signing-key-0123456789abcdef")

    @pytest.fixture
    def new_key(self) -> SecretStr:
        return SecretStr("new-signing-key-0123456789abcdef0123")

    @pytest.fixture
    def claims(self) -> AccessTokenClaims:
        return AccessTokenClaims(user_id=uuid.uuid4(), session_id=uuid.uuid4())

    @pytest.fixture
    def new_key_id(self, new_key: SecretStr, claims: AccessTokenClaims) -> str:
        """The `kid` the new key names its tokens with, for a token signed by hand."""
        token = JwtAccessTokenManager(key=new_key).create(user_id=claims.user_id, session_id=claims.session_id)
        return str(jwt.get_unverified_header(token)["kid"])

    def test__decode__fallback_key(self, former_key: SecretStr, new_key: SecretStr, claims: AccessTokenClaims) -> None:
        token = JwtAccessTokenManager(key=former_key).create(user_id=claims.user_id, session_id=claims.session_id)

        decoded = JwtAccessTokenManager(key=new_key, fallback_keys=[former_key]).decode(token)

        assert decoded == claims

    def test__create__current_key(self, former_key: SecretStr, new_key: SecretStr, claims: AccessTokenClaims) -> None:
        token = JwtAccessTokenManager(key=new_key, fallback_keys=[former_key]).create(
            user_id=claims.user_id,
            session_id=claims.session_id,
        )

        decoded = JwtAccessTokenManager(key=new_key).decode(token)

        assert decoded == claims

    def test__decode__unknown_key(self, former_key: SecretStr, new_key: SecretStr, claims: AccessTokenClaims) -> None:
        token = JwtAccessTokenManager(key=former_key).create(user_id=claims.user_id, session_id=claims.session_id)

        with pytest.raises(jwt.InvalidTokenError, match="The token names no known signing key"):
            JwtAccessTokenManager(key=new_key).decode(token)

    def test__decode__no_kid(self, new_key: SecretStr) -> None:
        # Signed with a known key all the same: a token issued before the key ids is refused
        token = jwt.encode({"sub": "user-id"}, new_key.get_secret_value(), algorithm=app_settings.JWT_ALGORITHM)

        with pytest.raises(jwt.InvalidTokenError, match="The token names no known signing key"):
            JwtAccessTokenManager(key=new_key).decode(token)

    def test__decode__no_sid(self, new_key: SecretStr, new_key_id: str) -> None:
        # A token issued before the sessions: refused, its client logs in again
        token = jwt.encode(
            {"sub": str(uuid.uuid4()), "exp": datetime.now(UTC) + timedelta(minutes=1)},
            new_key.get_secret_value(),
            algorithm=app_settings.JWT_ALGORITHM,
            headers={"kid": new_key_id},
        )

        with pytest.raises(jwt.MissingRequiredClaimError, match="sid"):
            JwtAccessTokenManager(key=new_key).decode(token)

    def test__decode__sid_not_uuid(self, new_key: SecretStr, new_key_id: str) -> None:
        token = jwt.encode(
            {"sub": str(uuid.uuid4()), "sid": "not-a-uuid", "exp": datetime.now(UTC) + timedelta(minutes=1)},
            new_key.get_secret_value(),
            algorithm=app_settings.JWT_ALGORITHM,
            headers={"kid": new_key_id},
        )

        with pytest.raises(jwt.InvalidTokenError, match="The token names no valid user or session"):
            JwtAccessTokenManager(key=new_key).decode(token)
