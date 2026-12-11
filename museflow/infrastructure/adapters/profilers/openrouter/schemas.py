from typing import Final

from pydantic import BaseModel
from pydantic import Field
from pydantic import field_validator

from museflow.domain.const import GENRE_MACRO_TAGS
from museflow.domain.const import GENRE_MESO_TAGS
from museflow.domain.const import GENRE_MICRO_TAGS
from museflow.domain.const import TASTE_WEIGHT_DECIMALS
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MoodTag
from museflow.infrastructure.adapters.common.llm.json_schema import JsonSchemaProperty

_VALID_IDENTITY_KEYS: Final[frozenset[str]] = frozenset(t.value for t in GenreTag) | frozenset(
    m.value for m in MoodTag
)

# One weight list per vocabulary tier: a single enum of every tag (178) is too large for some providers (Gemini)
_WEIGHT_TIERS: Final[dict[str, list[str]]] = {
    "genre_macro": [t.value for t in GENRE_MACRO_TAGS],
    "genre_meso": [t.value for t in GENRE_MESO_TAGS],
    "genre_micro": [t.value for t in GENRE_MICRO_TAGS],
    "mood": [m.value for m in MoodTag],
}

_MOOD_ENUM: Final[list[str]] = _WEIGHT_TIERS["mood"]

# Every tag sits in one tier only: `core_identity` keys the weights by tag alone
_TIER_BY_TAG: Final[dict[str, str]] = {tag: tier for tier, tags in _WEIGHT_TIERS.items() for tag in tags}


def _weighted_tags() -> JsonSchemaProperty:
    """A `{tag: weight}` map, as one list of `{key, value}` per tier since strict mode forbids free-form keys."""
    return JsonSchemaProperty.object(
        {
            tier: JsonSchemaProperty.array(
                JsonSchemaProperty.object(
                    {"key": JsonSchemaProperty.enum_string(tags), "value": JsonSchemaProperty.number()}
                )
            )
            for tier, tags in _WEIGHT_TIERS.items()
        }
    )


def split_weights(weights: dict[str, float]) -> dict[str, list[dict[str, str | float]]]:
    """Groups a `{tag: weight}` map by tier, the shape the response schema asks the model to write."""
    tiers: dict[str, list[dict[str, str | float]]] = {tier: [] for tier in _WEIGHT_TIERS}

    for key, value in weights.items():
        if key in _TIER_BY_TAG:
            tiers[_TIER_BY_TAG[key]].append({"key": key, "value": value})

    return tiers


class TechnicalFingerprint(BaseModel):
    energy: float
    acousticness: float
    rhythmic_complexity: float
    atmospheric: float
    instrumentalness: float


class TasteEra(BaseModel):
    era_label: str
    time_range: str
    technical_fingerprint: TechnicalFingerprint
    dominant_moods: list[str]
    periods: int = 1  # counted by the code, never asked of the model: a segment's era spans its one period

    @field_validator("dominant_moods", mode="before")
    @classmethod
    def _filter_moods(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [m for m in value if isinstance(m, str) and m in MoodTag]


class TasteProfileResponse(BaseModel):
    taste_timeline: list[TasteEra]
    core_identity: dict[str, float]
    current_vibe: dict[str, float]

    personality_archetype: str | None = None
    life_phase_insights: list[str] = Field(default_factory=list)

    musical_identity_summary: str | None = None
    behavioral_traits: dict[str, float] = Field(default_factory=dict)
    discovery_style: str | None = None

    @field_validator("core_identity", "current_vibe", mode="before")
    @classmethod
    def _from_weighted_tiers(cls, value: object) -> dict[str, float]:
        if not isinstance(value, dict) or not all(isinstance(items, list) for items in value.values()):
            raise ValueError(f"expected an object of {{key, value}} lists per tier, got {type(value).__name__}")
        weights = {
            item["key"]: round(item["value"], TASTE_WEIGHT_DECIMALS)
            for items in value.values()
            for item in items
            if item["key"] in _VALID_IDENTITY_KEYS
        }
        return {key: weight for key, weight in weights.items() if weight}  # a zero weight carries no signal

    @field_validator("behavioral_traits", mode="before")
    @classmethod
    def _null_traits(cls, value: object) -> object:
        return {} if value is None else value  # null until the reflection step


class TimelineMergeResponse(BaseModel):
    absorb: bool
    oldest_label: str | None = None


TASTE_PROFILE_SCHEMA: Final[JsonSchemaProperty] = JsonSchemaProperty.object(
    {
        "taste_timeline": JsonSchemaProperty.array(
            JsonSchemaProperty.object(
                {
                    "era_label": JsonSchemaProperty.string(),
                    "time_range": JsonSchemaProperty.string(),
                    "technical_fingerprint": JsonSchemaProperty.object(
                        {
                            "energy": JsonSchemaProperty.number(),
                            "acousticness": JsonSchemaProperty.number(),
                            "rhythmic_complexity": JsonSchemaProperty.number(),
                            "atmospheric": JsonSchemaProperty.number(),
                            "instrumentalness": JsonSchemaProperty.number(),
                        }
                    ),
                    "dominant_moods": JsonSchemaProperty.array(JsonSchemaProperty.enum_string(_MOOD_ENUM)),
                }
            )
        ),
        "core_identity": _weighted_tags(),
        "current_vibe": _weighted_tags(),
        "personality_archetype": JsonSchemaProperty.string(nullable=True),
        "life_phase_insights": JsonSchemaProperty.array(JsonSchemaProperty.string()),
        "musical_identity_summary": JsonSchemaProperty.string(nullable=True),
        "behavioral_traits": JsonSchemaProperty.object(
            {
                "openness": JsonSchemaProperty.number(),
                "adventurousness": JsonSchemaProperty.number(),
                "nostalgia_bias": JsonSchemaProperty.number(),
                "rhythmic_dependency": JsonSchemaProperty.number(),
            },
            nullable=True,
        ),
        "discovery_style": JsonSchemaProperty.string(nullable=True),
    }
)

TIMELINE_MERGE_SCHEMA: Final[JsonSchemaProperty] = JsonSchemaProperty.object(
    {
        "absorb": JsonSchemaProperty.boolean(),
        "oldest_label": JsonSchemaProperty.string(nullable=True),
    }
)
