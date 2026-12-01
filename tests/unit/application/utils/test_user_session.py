import uuid

import pytest

from museflow.application.utils.user_session import format_refresh_token
from museflow.application.utils.user_session import parse_refresh_token


class TestParseRefreshToken:
    def test__nominal(self) -> None:
        session_id = uuid.uuid4()

        assert parse_refresh_token(format_refresh_token(session_id, "s3cr-et_")) == (session_id, "s3cr-et_")

    @pytest.mark.parametrize(
        "refresh_token",
        [
            pytest.param("", id="empty"),
            pytest.param(str(uuid.UUID(int=1)), id="no_separator"),
            pytest.param(f"{uuid.UUID(int=1)}.", id="no_secret"),
            pytest.param("not-a-uuid.secret", id="not_a_uuid"),
        ],
    )
    def test__malformed(self, refresh_token: str) -> None:
        assert parse_refresh_token(refresh_token) is None
