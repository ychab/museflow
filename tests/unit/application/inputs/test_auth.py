from typing import Any

from pydantic import ValidationError

import pytest

from museflow.application.inputs.auth import OAuthProviderUserTokenCreateInput
from museflow.application.inputs.auth import OAuthProviderUserTokenUpdateInput


class TestOAuthProviderUserTokenUpdate:
    @pytest.mark.parametrize("data", [{"token_type": "bearer"}, {"token_type": None}])
    def test__validate_one_field_set__nominal(self, data: dict[str, Any]) -> None:
        auth_token_in = OAuthProviderUserTokenUpdateInput(**data)
        assert auth_token_in is not None

    def test__validate_one_field_set__error(self) -> None:
        with pytest.raises(ValueError, match="At least one field must be provided for update"):
            OAuthProviderUserTokenUpdateInput()


class TestOAuthProviderUserTokenInputs:
    @pytest.mark.parametrize("input_class", [OAuthProviderUserTokenCreateInput, OAuthProviderUserTokenUpdateInput])
    def test__error__input_hidden(
        self,
        input_class: type[OAuthProviderUserTokenCreateInput] | type[OAuthProviderUserTokenUpdateInput],
    ) -> None:
        with pytest.raises(ValidationError) as exc_info:
            input_class.model_validate({"token_access": ["an-access-token"]})

        assert "token_access\n  Input should be a valid string" in str(exc_info.value)
        assert "an-access-token" not in str(exc_info.value)
