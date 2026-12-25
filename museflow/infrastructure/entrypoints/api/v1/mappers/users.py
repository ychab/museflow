from museflow.application.inputs.user import UserPushSubscriptionSetInput
from museflow.application.inputs.user import UserUpdateInput
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPasswordUpdateRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPushSubscriptionSetRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserUpdateRequest


def to_user_update_input_from_update(user_in: UserUpdateRequest) -> UserUpdateInput:
    return UserUpdateInput(**user_in.model_dump(exclude_unset=True))


def to_user_update_input_from_password_update(user_in: UserPasswordUpdateRequest) -> UserUpdateInput:
    """The new password alone, without the current one, which the repository must never see."""
    return UserUpdateInput(password=user_in.new_password)


def to_user_push_subscription_set_input(
    subscription_in: UserPushSubscriptionSetRequest,
) -> UserPushSubscriptionSetInput:
    return UserPushSubscriptionSetInput(
        endpoint=subscription_in.endpoint,
        p256dh=subscription_in.keys.p256dh,
        auth=subscription_in.keys.auth,
    )
