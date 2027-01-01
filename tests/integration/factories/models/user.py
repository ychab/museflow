from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any

from argon2 import PasswordHasher as Argon2Hasher
from polyfactory import Use
from polyfactory.decorators import post_generated

from museflow.domain.enums import Locale
from museflow.infrastructure.adapters.database.models import EmailTokenModel
from museflow.infrastructure.adapters.database.models import UserIdentityModel
from museflow.infrastructure.adapters.database.models import UserModel
from museflow.infrastructure.adapters.database.models import UserPushSubscriptionModel
from museflow.infrastructure.adapters.database.models import UserSessionModel

from tests.integration.factories.models.base import BaseModelFactory


class UserModelFactory(BaseModelFactory[UserModel]):
    __model__ = UserModel

    email = Use(BaseModelFactory.__faker__.email)
    # The column's default, which polyfactory doesn't read: a test asserting a text in another language sets it
    locale = Locale.EN
    # As above
    client_settings: dict[str, str] = {}

    is_active = True

    @post_generated
    @classmethod
    def hashed_password(cls, password: str = "testtest") -> str:
        # The library itself: a factory is synchronous, the port is not
        return Argon2Hasher().hash(password)


class UserIdentityModelFactory(BaseModelFactory[UserIdentityModel]):
    __model__ = UserIdentityModel

    issuer = "https://accounts.google.com"


class UserSessionModelFactory(BaseModelFactory[UserSessionModel]):
    __model__ = UserSessionModel

    expires_at = Use(lambda: datetime.now(UTC) + timedelta(days=30))

    @classmethod
    async def create_async(cls, **kwargs: Any) -> UserSessionModel:
        if "user_id" not in kwargs:
            user = await UserModelFactory.create_async()
            kwargs["user_id"] = user.id

        return await super().create_async(**kwargs)


class UserPushSubscriptionModelFactory(BaseModelFactory[UserPushSubscriptionModel]):
    __model__ = UserPushSubscriptionModel

    # Real keys, as the API checks: nothing is encrypted for a drawn text
    p256dh = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
    auth = "BTBZMqHH6r4Tts7J_aSIgg"

    @classmethod
    async def create_async(cls, **kwargs: Any) -> UserPushSubscriptionModel:
        if "session_id" not in kwargs:
            user_session = await UserSessionModelFactory.create_async()
            kwargs["session_id"] = user_session.id

        return await super().create_async(**kwargs)


class EmailTokenModelFactory(BaseModelFactory[EmailTokenModel]):
    __model__ = EmailTokenModel

    email = Use(BaseModelFactory.__faker__.email)
    # A link of no account, as a registration's or a reset's: a drawn UUID would break the foreign key
    user_id = None
    # Only a registration's link has one: its tests set it
    locale = None

    expires_at = Use(lambda: datetime.now(UTC) + timedelta(days=1))
