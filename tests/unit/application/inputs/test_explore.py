from typing import Any

from pydantic import ValidationError

import pytest

from museflow.application.inputs.explore import CreateExplorationPlaylistConfigInput
from museflow.application.inputs.explore import CreateExplorationPlaylistJobInput
from museflow.domain.const import DISCOVERY_PROMPT_MAX_LENGTH


class TestCreateExplorationPlaylistConfigInput:
    @pytest.mark.parametrize(
        "field",
        ["max_attempts", "artist_tracks_concurrency", "artists_limit", "artists_per_attempt"],
    )
    @pytest.mark.parametrize("value", [0, -1])
    def test__below_one(self, field: str, value: int) -> None:
        kwargs: dict[str, Any] = {field: value}

        with pytest.raises(ValueError, match=f"{field} must be at least 1"):
            CreateExplorationPlaylistConfigInput(**kwargs)


class TestCreateExplorationPlaylistJobInput:
    def test__prompt__cleaned(self) -> None:
        assert CreateExplorationPlaylistJobInput(prompt=" calm\x00and\nacoustic ").prompt == "calm and acoustic"

    @pytest.mark.parametrize(
        ("prompt", "match"),
        [
            pytest.param("  ", "at least 1 character", id="blank"),
            pytest.param("\x00", "at least 1 character", id="control_chars"),
            pytest.param(
                "x" * (DISCOVERY_PROMPT_MAX_LENGTH + 1),
                f"at most {DISCOVERY_PROMPT_MAX_LENGTH} characters",
                id="too_long",
            ),
        ],
    )
    def test__prompt__invalid(self, prompt: str, match: str) -> None:
        with pytest.raises(ValidationError, match=match):
            CreateExplorationPlaylistJobInput(prompt=prompt)
