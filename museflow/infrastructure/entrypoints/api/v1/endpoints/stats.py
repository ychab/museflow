from typing import Annotated
from typing import Any
from typing import Final

from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
from fastapi import status

from museflow.application.use_cases.stats_artist_candidates_get import get_artist_candidates
from museflow.application.use_cases.stats_top_artists_get import get_top_artists
from museflow.application.use_cases.stats_top_tags_get import get_top_tags
from museflow.application.use_cases.stats_top_tracks_get import get_top_tracks
from museflow.domain.const import ARTIST_CANDIDATE_MAX_TRACKS
from museflow.domain.const import ARTIST_CANDIDATE_MIN_AVG
from museflow.domain.const import DISCOVERY_TRACK_SCORE_MAX
from museflow.domain.const import DISCOVERY_TRACK_SCORE_MIN
from museflow.domain.enums import EnrichField
from museflow.domain.enums import GenreTier
from museflow.domain.enums import RankingSortBy
from museflow.domain.enums import SourceFilter
from museflow.domain.enums import TrackSortBy
from museflow.infrastructure.entrypoints.api.const import STATS_LIMIT_DEFAULT
from museflow.infrastructure.entrypoints.api.const import STATS_LIMIT_MAX
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import StatsConfidenceDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.mappers.stats import to_artist_ranking_response
from museflow.infrastructure.entrypoints.api.v1.mappers.stats import to_tag_ranking_response
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import ArtistCandidateResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import ArtistCandidatesResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import ScoreRange
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import TopArtistsResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import TopTagsResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import TopTracksResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackResponse

# Accepted risk: no rate limit. A ranking aggregates all of the user's tracks: a user flooding these routes loads the
# shared database. A per-user limit, as on the login, would close it.
router = APIRouter()


def get_score_range(
    score_min: Annotated[
        int | None,
        Query(ge=DISCOVERY_TRACK_SCORE_MIN, le=DISCOVERY_TRACK_SCORE_MAX, description="The lowest rating counted"),
    ] = None,
    score_max: Annotated[
        int | None,
        Query(ge=DISCOVERY_TRACK_SCORE_MIN, le=DISCOVERY_TRACK_SCORE_MAX, description="The highest rating counted"),
    ] = None,
) -> ScoreRange:
    # Not an empty ranking: a client swapping the bounds would take it for a library without such ratings
    if score_min is not None and score_max is not None and score_min > score_max:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The lowest rating cannot be above the highest",
        )

    return ScoreRange(score_min=score_min, score_max=score_max)


ScoreRangeDep = Annotated[ScoreRange, Depends(get_score_range)]

SourceQuery = Annotated[SourceFilter, Query(description="The tracks counted: by where they come from")]
LimitQuery = Annotated[int, Query(ge=1, le=STATS_LIMIT_MAX, description="How many rows to answer, the first ones")]

INVALID_REQUEST_RESPONSE: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": ProblemDetails,
        "description": "The request is invalid, or its lowest rating is above its highest",
    },
}


@router.get("/artists", name="stats_top_artists_get", responses=INVALID_REQUEST_RESPONSE)
async def view_top_artists(
    *,
    source: SourceQuery = SourceFilter.ALL,
    score_range: ScoreRangeDep,
    confidence: StatsConfidenceDep,
    sort: Annotated[RankingSortBy, Query(description="What ranks the artists")] = RankingSortBy.OVERALL,
    limit: LimitQuery = STATS_LIMIT_DEFAULT,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> TopArtistsResponse:
    """The user's artists, ranked: each one by its primary artist's tracks."""
    rankings = await get_top_artists(
        user_id=current_user.id,
        source=source,
        score_min=score_range.score_min,
        score_max=score_range.score_max,
        confidence=confidence,
        sort=sort,
        limit=limit,
        uow=uow,
    )
    return TopArtistsResponse(items=[to_artist_ranking_response(ranking) for ranking in rankings])


@router.get(
    "/tags",
    name="stats_top_tags_get",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, its lowest rating is above its highest, or it gives a genre tier "
            "to another field",
        },
    },
)
async def view_top_tags(
    *,
    field: Annotated[EnrichField, Query(description="The tags ranked")] = EnrichField.GENRE,
    tier: Annotated[GenreTier | None, Query(description="Genres only: the tier ranked; null ranks them all")] = None,
    source: SourceQuery = SourceFilter.ALL,
    score_range: ScoreRangeDep,
    confidence: StatsConfidenceDep,
    sort: Annotated[RankingSortBy, Query(description="What ranks the tags")] = RankingSortBy.OVERALL,
    limit: LimitQuery = STATS_LIMIT_DEFAULT,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> TopTagsResponse:
    """The user's genres, moods or locales, ranked: a track counts in each of its tags."""
    # Not silently ignored: a client would take a ranking of all the moods for one of a tier
    if tier is not None and field != EnrichField.GENRE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A tier applies to the genres only",
        )

    result = await get_top_tags(
        user_id=current_user.id,
        field=field,
        tier=tier,
        source=source,
        score_min=score_range.score_min,
        score_max=score_range.score_max,
        confidence=confidence,
        sort=sort,
        limit=limit,
        uow=uow,
    )

    return TopTagsResponse(
        items=[to_tag_ranking_response(ranking) for ranking in result.rankings],
        unenriched_count=result.unenriched_count,
    )


@router.get("/tracks", name="stats_top_tracks_get", responses=INVALID_REQUEST_RESPONSE)
async def view_top_tracks(
    *,
    score_range: ScoreRangeDep,
    sort: Annotated[TrackSortBy, Query(description="What ranks the tracks")] = TrackSortBy.SCORE,
    limit: LimitQuery = STATS_LIMIT_DEFAULT,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> TopTracksResponse:
    """The user's rated tracks, ranked; at equal rank, by primary artist."""
    tracks = await get_top_tracks(
        user_id=current_user.id,
        score_min=score_range.score_min,
        score_max=score_range.score_max,
        sort=sort,
        limit=limit,
        uow=uow,
    )
    return TopTracksResponse(items=[TrackResponse.model_validate(track) for track in tracks])


@router.get("/artist-candidates", name="stats_artist_candidates_get")
async def view_artist_candidates(
    *,
    source: SourceQuery = SourceFilter.ALL,
    max_tracks: Annotated[
        int, Query(ge=1, description="The most tracks an artist may have to be a candidate")
    ] = ARTIST_CANDIDATE_MAX_TRACKS,
    min_avg: Annotated[
        float,
        Query(
            ge=DISCOVERY_TRACK_SCORE_MIN,
            le=DISCOVERY_TRACK_SCORE_MAX,
            description="The lowest average rating an artist may have to be a candidate",
        ),
    ] = ARTIST_CANDIDATE_MIN_AVG,
    limit: LimitQuery = STATS_LIMIT_DEFAULT,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> ArtistCandidatesResponse:
    """Artists to explore: few tracks in the library, but well rated. The best average first."""
    candidates = await get_artist_candidates(
        user_id=current_user.id,
        source=source,
        max_tracks=max_tracks,
        min_avg=min_avg,
        limit=limit,
        uow=uow,
    )
    return ArtistCandidatesResponse(
        items=[ArtistCandidateResponse.model_validate(candidate) for candidate in candidates]
    )
