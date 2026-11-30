import uuid

from fastapi import APIRouter
from fastapi import status

from museflow.application.use_cases.blacklist_add import AddToBlacklistUseCase
from museflow.application.use_cases.blacklist_artist_list import get_blacklisted_artists
from museflow.application.use_cases.blacklist_remove import RemoveFromBlacklistUseCase
from museflow.application.use_cases.blacklist_track_list import get_blacklisted_tracks
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import PageParamsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.schemas.blacklist import BlacklistArtistCreateRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.blacklist import BlacklistedArtistResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.blacklist import BlacklistedTrackResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.blacklist import BlacklistPurgeResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.blacklist import BlacklistTrackCreateRequest
from museflow.infrastructure.entrypoints.api.v1.schemas.common import PageResponse

router = APIRouter()


@router.get("/artists", name="blacklist_artist_list")
async def list_blacklisted_artists(
    page_params: PageParamsDep,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PageResponse[BlacklistedArtistResponse]:
    """The artists the user blacklisted, the newest first: no playlist suggests any of their tracks."""
    page = await get_blacklisted_artists(
        user=current_user, uow=uow, limit=page_params.limit, offset=page_params.offset
    )
    return PageResponse[BlacklistedArtistResponse].model_validate(page)


@router.get("/tracks", name="blacklist_track_list")
async def list_blacklisted_tracks(
    page_params: PageParamsDep,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PageResponse[BlacklistedTrackResponse]:
    """The tracks the user blacklisted, the newest first: no playlist suggests them."""
    page = await get_blacklisted_tracks(user=current_user, uow=uow, limit=page_params.limit, offset=page_params.offset)
    return PageResponse[BlacklistedTrackResponse].model_validate(page)


@router.post("/artists", name="blacklist_artist_add", status_code=status.HTTP_201_CREATED)
async def add_blacklisted_artist(
    artist_in: BlacklistArtistCreateRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> BlacklistedArtistResponse:
    """Blacklists an artist, matched whatever the case and accents: sent again, it answers the same entry."""
    artist = await AddToBlacklistUseCase(uow=uow).add_artist(
        user_id=current_user.id, artist_name=artist_in.artist_name
    )
    return BlacklistedArtistResponse.model_validate(artist)


@router.post("/tracks", name="blacklist_track_add", status_code=status.HTTP_201_CREATED)
async def add_blacklisted_track(
    track_in: BlacklistTrackCreateRequest,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> BlacklistedTrackResponse:
    """Blacklists a track by its name and primary artist, matched whatever the case and accents: sent again, it
    answers the same entry.
    """
    track = await AddToBlacklistUseCase(uow=uow).add_track(
        user_id=current_user.id, name=track_in.name, artist_name=track_in.artist_name
    )
    return BlacklistedTrackResponse.model_validate(track)


@router.delete(
    "/{item_id}",
    name="blacklist_remove",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no such blacklist entry"}
    },
)
async def remove_from_blacklist(
    item_id: uuid.UUID,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Removes an artist or a track from the blacklist."""
    await RemoveFromBlacklistUseCase(uow=uow).remove(user_id=current_user.id, item_ids=[item_id])


@router.delete("", name="blacklist_purge")
async def purge_blacklist(
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> BlacklistPurgeResponse:
    """Removes every artist and track from the blacklist."""
    deleted_count = await RemoveFromBlacklistUseCase(uow=uow).purge(user_id=current_user.id)
    return BlacklistPurgeResponse(deleted_count=deleted_count)
