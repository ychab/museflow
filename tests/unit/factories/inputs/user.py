from polyfactory.factories.dataclass_factory import DataclassFactory
from polyfactory.factories.pydantic_factory import ModelFactory

from museflow.application.inputs.user import UserCreateInput
from museflow.application.inputs.user import UserPushSubscriptionSetInput
from museflow.application.inputs.user import UserUpdateInput


class UserCreateInputFactory(ModelFactory[UserCreateInput]):
    __model__ = UserCreateInput
    # An account with a password, as most: a test of one opened with Google sets None
    __allow_none_optionals__ = False


class UserUpdateInputFactory(ModelFactory[UserUpdateInput]):
    __model__ = UserUpdateInput
    # Force all optional fields to have real values so bulk-update tests exercise every field.
    __allow_none_optionals__ = False


class UserPushSubscriptionSetInputFactory(DataclassFactory[UserPushSubscriptionSetInput]):
    __model__ = UserPushSubscriptionSetInput
