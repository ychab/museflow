from argon2 import PasswordHasher as Argon2Hasher
from polyfactory import Use
from polyfactory.decorators import post_generated

from museflow.infrastructure.adapters.database.models import UserModel

from tests.integration.factories.models.base import BaseModelFactory


class UserModelFactory(BaseModelFactory[UserModel]):
    __model__ = UserModel

    email = Use(BaseModelFactory.__faker__.email)

    is_active = True

    @post_generated
    @classmethod
    def hashed_password(cls, password: str = "testtest") -> str:
        # The library itself: a factory is synchronous, the port is not
        return Argon2Hasher().hash(password)
