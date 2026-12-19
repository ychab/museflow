import uuid
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta

from pydantic import BaseModel
from pydantic import Field
from pydantic import field_validator

from museflow.domain.const import TRACK_FINGERPRINT_MAX_LENGTH
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.domain.types import LLMBudgetAmounts
from museflow.domain.types import LocaleCode
from museflow.domain.utils.text import validate_locales


@dataclass(frozen=True, kw_only=True)
class EnrichTracksConfigInput:
    fields: frozenset[EnrichField] = frozenset(EnrichField)
    # Only these tracks, e.g. a fixed sample to compare models on; the whole catalog when None
    fingerprints: list[str] | None = None
    # Only the tracks of this listener's library, their most played first; every listener's when None
    listener_id: uuid.UUID | None = None
    force: bool = False
    batch_size: int = 200
    limit: int | None = None
    # Each failed batch may still be billed (e.g. truncated replies): stop after this many failures in a row
    max_consecutive_failures: int = 3
    # Only the tracks among each listener's most played; None: every track, those without a listener last
    max_tracks_per_listener: int | None = None
    # The service's, checked before each batch; None: uncapped, its spend still counts
    budgets: LLMBudgetAmounts | None = None
    # No batch starts past it
    deadline: datetime | None = None
    # How long a batch holds its tracks: far longer than a batch, and as long a wait for a track left without an answer
    retry_after: timedelta = timedelta(days=1)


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
