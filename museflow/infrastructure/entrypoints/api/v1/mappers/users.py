from museflow.application.inputs.user import UserUpdateInput
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserUpdateRequest


def to_user_update_input(user_in: UserUpdateRequest) -> UserUpdateInput:
    """The update alone, without the current password, which the repository must never see."""
    return UserUpdateInput.model_validate(
        user_in.model_dump(include=set(UserUpdateInput.model_fields), exclude_unset=True)
    )
