from pydantic import ValidationError

import pytest

from museflow.application.inputs.discovery import CreateDiscoveryPlaylistConfigInput
from museflow.application.inputs.discovery import CreateDiscoveryPlaylistJobInput
from museflow.domain.const import DISCOVERY_PROMPT_MAX_LENGTH
from museflow.domain.enums import DiscoveryFocus


class TestCreateDiscoveryPlaylistConfigInput:
    @pytest.mark.parametrize("max_attempts", [0, -1])
    def test__max_attempts__below_one(self, max_attempts: int) -> None:
        with pytest.raises(ValueError, match="max_attempts must be at least 1"):
            CreateDiscoveryPlaylistConfigInput(max_attempts=max_attempts)

    @pytest.mark.parametrize("artist_tracks_concurrency", [0, -1])
    def test__artist_tracks_concurrency__below_one(self, artist_tracks_concurrency: int) -> None:
        with pytest.raises(ValueError, match="artist_tracks_concurrency must be at least 1"):
            CreateDiscoveryPlaylistConfigInput(artist_tracks_concurrency=artist_tracks_concurrency)

    @pytest.mark.parametrize(
        ("prompt", "focus", "expected_focus"),
        [
            pytest.param(None, None, DiscoveryFocus.EXPANSION, id="no_prompt__default"),
            pytest.param("", None, DiscoveryFocus.EXPANSION, id="empty_prompt__default"),
            pytest.param("lo-fi jazz", None, None, id="prompt__no_focus"),
            pytest.param(
                "lo-fi jazz", DiscoveryFocus.CULTURAL_BRIDGE, DiscoveryFocus.CULTURAL_BRIDGE, id="prompt__focus"
            ),
        ],
    )
    def test__focus__resolved(
        self,
        prompt: str | None,
        focus: DiscoveryFocus | None,
        expected_focus: DiscoveryFocus | None,
    ) -> None:
        assert CreateDiscoveryPlaylistConfigInput(prompt=prompt, focus=focus).focus == expected_focus


class TestCreateDiscoveryPlaylistJobInput:
    def test__prompt__cleaned(self) -> None:
        assert CreateDiscoveryPlaylistJobInput(prompt=" calm\x00and\nacoustic ").prompt == "calm and acoustic"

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
            CreateDiscoveryPlaylistJobInput(prompt=prompt)
