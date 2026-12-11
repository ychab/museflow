import uuid
from typing import Annotated
from typing import Literal

from fastapi import APIRouter
from fastapi import HTTPException
from fastapi import Query
from fastapi import status

from museflow.application.use_cases.track_rate import RateTrackUseCase
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.enums import SourceFilter
from museflow.domain.mappers.track import to_track_source
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import PageParamsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.mappers.tracks import to_track_response
from museflow.infrastructure.entrypoints.api.v1.schemas.common import PageResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.ratings import TrackRatingRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.ratings import TrackRatingsResetResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.tracks import TrackResponse

# Under the tracks' paths, as a rating belongs to its track, but a section of its own in the OpenAPI docs: every rating
# action reads at a glance.
router = APIRouter()


@router.get(
    "/unrated",
    name="track_unrated_list",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ProblemDetails,
            "description": "The request is invalid, or filters the discovery tracks by artist",
        },
    },
)
async def list_unrated_tracks(
    *,
    source: Annotated[
        Literal[SourceFilter.HISTORY, SourceFilter.DISCOVERY],
        Query(description="The tracks to rate: from the imported history, or suggested by a discovery playlist"),
    ],
    artist: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=TRACK_NAME_MAX_LENGTH,
            description="History only: the tracks of this primary artist",
        ),
    ] = None,
    page_params: PageParamsDep,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PageResponse[TrackResponse]:
    """The next tracks to rate: the history ones the most played first, without those whose rating was skipped for
    good; the discovery ones the newest first.

    Rate or skip them, then ask the first page again: a rated track leaves the list, and shifts the next pages. A
    playlist's tracks, with their ratings, come with the playlist.
    """
    # Not silently ignored: a client filtering by artist would take the whole list for that artist's
    if source == SourceFilter.DISCOVERY and artist is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The artist filter applies to the history tracks only",
        )

    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    if source == SourceFilter.HISTORY:
        page = await use_case.find_history_tracks(limit=page_params.limit, artist=artist, offset=page_params.offset)
    else:
        page = await use_case.find_discovery_tracks(limit=page_params.limit, offset=page_params.offset)

    return PageResponse[TrackResponse](
        items=[to_track_response(user_track) for user_track in page.items],
        total=page.total,
        limit=page_params.limit,
        offset=page.offset,
    )


@router.delete("/ratings", name="track_ratings_reset")
async def reset_ratings(
    *,
    source: Annotated[
        SourceFilter,
        Query(description="The tracks whose ratings are cleared, so that they are rated again; `all` clears them all"),
    ],
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> TrackRatingsResetResponse:
    """Clears the ratings and the rating skips of every track of a source: they are offered for rating again.

    A track can come from both sources: one played after a discovery playlist suggested it is cleared with either.
    """
    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    reset_count = await use_case.reset_scores(source=to_track_source(source))
    return TrackRatingsResetResponse(reset_count=reset_count)


@router.put(
    "/{track_id}/rating",
    name="track_rate",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such track"}},
)
async def rate_track(
    track_id: uuid.UUID,
    rating_in: TrackRatingRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Rates a track, or rates it again: the latest score wins."""
    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    await use_case.rate(user_track_id=track_id, score=rating_in.score)


@router.put(
    "/{track_id}/rating/skip",
    name="track_rating_skip",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such track"}},
)
async def skip_track_rating(
    track_id: uuid.UUID,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Skips the rating of a track for good: it never comes back among the unrated history tracks."""
    use_case = RateTrackUseCase(user_id=current_user.id, provider=None, uow=uow)
    await use_case.skip_rating(user_track_id=track_id)
