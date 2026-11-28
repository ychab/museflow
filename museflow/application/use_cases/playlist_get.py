import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.user import User
from museflow.domain.exceptions import PlaylistNotFoundError


async def get_playlist(
    user: User,
    playlist_id: uuid.UUID,
    uow: UnitOfWorkPort,
) -> Playlist:
    async with uow:
        playlist = await uow.playlists.get(user.id, playlist_id)

    if playlist is None:
        raise PlaylistNotFoundError()

    return playlist


async def get_playlist_by_job(user: User, job_id: uuid.UUID, uow: UnitOfWorkPort) -> Playlist | None:
    """The playlist the job created, or None while it created none: a retry of the job returns it as is."""
    async with uow:
        return await uow.playlists.get_by_job_id(user.id, job_id)
