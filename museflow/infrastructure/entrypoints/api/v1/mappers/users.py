from museflow.application.inputs.user import UserUpdateInput
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserPasswordUpdateRequest


def to_user_update_input(user_in: UserPasswordUpdateRequest) -> UserUpdateInput:
    """The new password alone, without the current one, which the repository must never see."""
    return UserUpdateInput(password=user_in.new_password)
