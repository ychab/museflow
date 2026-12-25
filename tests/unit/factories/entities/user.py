import base64
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from polyfactory import Use
from polyfactory.decorators import post_generated
from polyfactory.factories.dataclass_factory import DataclassFactory

from museflow.domain.entities.user import EmailToken
from museflow.domain.entities.user import User
from museflow.domain.entities.user import UserPushSubscription


class UserFactory(DataclassFactory[User]):
    __model__ = User

    is_active = True

    @post_generated
    @classmethod
    def hashed_password(cls, password: str = "testtest") -> str:
        return base64.b64encode(password.encode()).decode()


class UserPushSubscriptionFactory(DataclassFactory[UserPushSubscription]):
    __model__ = UserPushSubscription


class EmailTokenFactory(DataclassFactory[EmailToken]):
    __model__ = EmailToken
    __use_defaults__ = True

    # A live link: a test of an expired one sets it in the past
    expires_at = Use(lambda: datetime.now(UTC) + timedelta(hours=1))
