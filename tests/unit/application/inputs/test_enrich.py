from pydantic import ValidationError

import pytest

from museflow.application.inputs.enrich import EnrichmentEntryInput


class TestEnrichmentEntryInput:
    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            ({"locales": ["fr", "EN", "xyz"]}, ["fr", "en"]),
            ({"locales": ["xyz"]}, None),
            ({"locales": []}, []),
            ({"locales": "fr"}, None),
            ({}, None),
        ],
    )
    def test__locales__sanitized(self, data: dict[str, object], expected: list[str] | None) -> None:
        entry = EnrichmentEntryInput.model_validate({"fingerprint": "abc", **data})

        assert entry.locales == expected

    def test__genres_and_moods__deduplicated(self) -> None:
        entry = EnrichmentEntryInput.model_validate(
            {"fingerprint": "abc", "genres": ["rock", "jazz", "rock", "unknown"], "moods": ["chill", "chill"]}
        )

        assert entry.genres == ["rock", "jazz"]
        assert entry.moods == ["chill"]

    def test__fingerprint__too_long(self) -> None:
        with pytest.raises(ValidationError):
            EnrichmentEntryInput.model_validate({"fingerprint": "x" * 2_049})
