from dataclasses import dataclass

from pydantic import BaseModel
from pydantic import Field
from pydantic import field_validator

from museflow.domain.const import TRACK_FINGERPRINT_MAX_LENGTH
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.types import LocaleCode
from museflow.domain.utils.text import validate_locales


@dataclass(frozen=True, kw_only=True)
class EnrichTracksConfigInput:
    fields: frozenset[EnrichField] = frozenset(EnrichField)
    # Only these tracks, e.g. a fixed sample to compare models on; all the user's tracks when None
    fingerprints: list[str] | None = None
    force: bool = False
    batch_size: int = 200
    limit: int | None = None
    # Each failed batch may still be billed (e.g. truncated replies): stop after this many failures in a row
    max_consecutive_failures: int = 3


class EnrichmentEntryInput(BaseModel):
    fingerprint: str = Field(max_length=TRACK_FINGERPRINT_MAX_LENGTH)

    genres: list[GenreTag] = []
    moods: list[MoodTag] = []
    locales: list[LocaleCode] | None = None

    @field_validator("locales", mode="before")
    @classmethod
    def _filter_locales(cls, value: object) -> list[str] | None:
        return validate_locales(value)

    @field_validator("genres", mode="before")
    @classmethod
    def _filter_genres(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        # Deduplicated, as the locales: a list no longer than the vocabulary
        return list(dict.fromkeys(g for g in value if isinstance(g, str) and g in GenreTag))

    @field_validator("moods", mode="before")
    @classmethod
    def _filter_moods(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return list(dict.fromkeys(m for m in value if isinstance(m, str) and m in MoodTag))
