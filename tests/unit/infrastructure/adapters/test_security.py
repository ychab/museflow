from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest
from argon2 import PasswordHasher as Argon2Hasher

from museflow.infrastructure.adapters.security import Argon2PasswordHasher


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
