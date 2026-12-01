from museflow.infrastructure.entrypoints.api.v1.mappers.users import to_user_update_input
from museflow.infrastructure.entrypoints.api.v1.schemas.users import UserUpdateRequest


class TestToUserUpdateInput:
    def test__current_password_dropped(self) -> None:
        user_update_request = UserUpdateRequest(password="blahblah", current_password="testtest")

        user_in = to_user_update_input(user_update_request)

        assert user_in.model_dump(exclude_unset=True) == {"password": "blahblah"}

    def test__unset_fields_stay_unset(self) -> None:
        user_update_request = UserUpdateRequest(email="Foo@Example.com", current_password="testtest")

        user_in = to_user_update_input(user_update_request)

        assert user_in.model_fields_set == {"email"}
        assert user_in.email == "foo@example.com"
