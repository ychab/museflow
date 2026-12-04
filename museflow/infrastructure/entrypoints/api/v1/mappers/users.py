from museflow.application.inputs.user import UserUpdateInput
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPasswordUpdateRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserUpdateRequest


def to_user_update_input(user_in: UserUpdateRequest) -> UserUpdateInput:
    """The update alone, without the current password, which the repository must never see."""
    return UserUpdateInput(email=user_in.email)


def to_user_update_input_from_password_update(user_in: UserPasswordUpdateRequest) -> UserUpdateInput:
    """The new password alone, without the current one, which the repository must never see."""
    return UserUpdateInput(password=user_in.new_password)
