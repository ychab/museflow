from pydantic import ValidationError

import pytest

from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.domain.const import PLAYLIST_TITLE_MAX_LENGTH


class TestCreateHistoryPlaylistJobInput:
    def test__title__cleaned(self) -> None:
        assert CreateHistoryPlaylistJobInput(title=" Friday\x00night ").title == "Friday night"

    @pytest.mark.parametrize(
        "title",
        [
            pytest.param("  ", id="blank"),
            pytest.param("\x00", id="control_chars"),
            pytest.param("x" * (PLAYLIST_TITLE_MAX_LENGTH + 1), id="too_long"),
        ],
    )
    def test__title__invalid(self, title: str) -> None:
        with pytest.raises(ValidationError, match="title"):
            CreateHistoryPlaylistJobInput(title=title)
