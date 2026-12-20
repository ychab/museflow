from pydantic import ValidationError

import pytest

from museflow.application.inputs.playlist import IMPORTED_PROMPT_MAX_LENGTH
from museflow.application.inputs.playlist import CreateHistoryPlaylistJobInput
from museflow.application.inputs.playlist import PlaylistEntryInput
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


class TestPlaylistEntryInput:
    def test__dominant_genre__not_macro(self) -> None:
        with pytest.raises(ValidationError, match="Not a macro genre"):
            PlaylistEntryInput.model_validate(
                {
                    "provider": "spotify",
                    "provider_id": "playlist-id",
                    "type": "history",
                    "title": "Fictional Playlist",
                    "dominant_genre": "indie-rock",
                    "created_at": "2026-01-15T10:30:00Z",
                    "tracks": [],
                }
            )

    def test__prompt__too_long(self) -> None:
        with pytest.raises(ValidationError, match=f"at most {IMPORTED_PROMPT_MAX_LENGTH} characters"):
            PlaylistEntryInput.model_validate(
                {
                    "provider": "spotify",
                    "provider_id": "playlist-id",
                    "type": "discovery",
                    "title": "Fictional Playlist",
                    "prompt": "x" * (IMPORTED_PROMPT_MAX_LENGTH + 1),
                    "created_at": "2026-01-15T10:30:00Z",
                    "tracks": [],
                }
            )
