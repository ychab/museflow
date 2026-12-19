from typing import Final

from pydantic import BaseModel
from pydantic import Field
from pydantic import field_validator

from museflow.domain.const import GENRE_MACRO_TAGS
from museflow.domain.enums import GenreTag
from museflow.infrastructure.adapters.common.llm.json_schema import JsonSchemaProperty


class SuggestedArtist(BaseModel):
    name: str = Field(..., min_length=1)
    sound: str
    score: float
    # Required by the strict schema; a model that leaves it out asks for no artist's own tracks.
    requested: bool = False


class DiscoveryArtistsResponse(BaseModel):
    reasoning: str
    strategy_label: str
    recommended_artists: list[SuggestedArtist]
    suggested_playlist_name: str


DISCOVERY_ARTISTS_SCHEMA: Final[JsonSchemaProperty] = JsonSchemaProperty.object(
    {
        "reasoning": JsonSchemaProperty.string(),
        "strategy_label": JsonSchemaProperty.string(),
        "recommended_artists": JsonSchemaProperty.array(
            JsonSchemaProperty.object(
                {
                    "name": JsonSchemaProperty.string(),
                    "sound": JsonSchemaProperty.string(),
                    "score": JsonSchemaProperty.number(),
                    "requested": JsonSchemaProperty.boolean(),
                }
            )
        ),
        "suggested_playlist_name": JsonSchemaProperty.string(),
    }
)


class PickedTrack(BaseModel):
    id: str
    score: float
    genre: GenreTag

    @field_validator("genre")
    @classmethod
    def _check_macro(cls, genre: GenreTag) -> GenreTag:
        # The strict schema allows the macro genres only, which a model ignoring it would not keep to
        if genre not in GENRE_MACRO_TAGS:
            raise ValueError(f"Not a macro genre: {genre}")
        return genre


_PICKED_TRACK_SCHEMA: Final[JsonSchemaProperty] = JsonSchemaProperty.object(
    {
        "id": JsonSchemaProperty.string(),
        "score": JsonSchemaProperty.number(),
        "genre": JsonSchemaProperty.enum_string([genre.value for genre in GENRE_MACRO_TAGS]),
    }
)


class DiscoveryPicksResponse(BaseModel):
    picks: list[PickedTrack]


DISCOVERY_PICKS_SCHEMA: Final[JsonSchemaProperty] = JsonSchemaProperty.object(
    {"picks": JsonSchemaProperty.array(_PICKED_TRACK_SCHEMA)}
)


class ExplorationPicksResponse(DiscoveryPicksResponse):
    # Required by the strict schema; the picks of a model that leaves it out are paid, so kept without a name.
    suggested_playlist_name: str = ""


EXPLORATION_PICKS_SCHEMA: Final[JsonSchemaProperty] = JsonSchemaProperty.object(
    {
        # The picks first: the model names what it has just chosen
        "picks": JsonSchemaProperty.array(_PICKED_TRACK_SCHEMA),
        "suggested_playlist_name": JsonSchemaProperty.string(),
    }
)
