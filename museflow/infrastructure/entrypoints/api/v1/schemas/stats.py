from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackResponse


class ScoreRange(BaseModel):
    score_min: int | None
    score_max: int | None


class RankingResponse(BaseModel):
    """The totals of a group of tracks (an artist, a tag) and the scores that rank it."""

    track_count: int = Field(description="The group's distinct tracks")
    plays_count: int = Field(description="The plays of the group's tracks, from the imported history")
    rated_count: int = Field(description="The group's tracks whose rating is in the requested range")
    rate_avg: float | None = Field(description="The plain average of those ratings; null when none is rated")
    quality_score: float | None = Field(
        description="The average pulled toward the library's, the more the fewer ratings; null when none is rated"
    )
    overall_score: float = Field(description="Breadth, depth and quality blended: the default ranking")


class ArtistRankingResponse(RankingResponse):
    artist: str


class TagRankingResponse(RankingResponse):
    tag: str = Field(description="A genre, a mood or a locale")


class TopArtistsResponse(BaseModel):
    items: list[ArtistRankingResponse]


class TopTagsResponse(BaseModel):
    items: list[TagRankingResponse]
    unenriched_count: int = Field(description="The tracks without any tag of the field, left out of the ranking")


class TopTracksResponse(BaseModel):
    items: list[TrackResponse]


class ArtistCandidateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    artist: str
    avg_score: float = Field(description="The average of the artist's rated tracks")
    rated_count: int
    total_count: int = Field(description="The artist's tracks, rated or not")


class ArtistCandidatesResponse(BaseModel):
    items: list[ArtistCandidateResponse]
