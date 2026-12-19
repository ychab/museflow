from pydantic import ValidationError

import pytest

from museflow.application.inputs.playlist import PlaylistEntryInput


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
