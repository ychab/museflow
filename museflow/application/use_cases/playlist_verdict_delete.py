import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.exceptions import PlaylistNotFoundError


async def delete_playlist_verdict(user: User, playlist_id: uuid.UUID, uow: UnitOfWorkPort) -> None:
    """Takes the user's verdict on a playlist back; without one, does nothing.

    Raises:
        PlaylistNotFoundError: If the user has no such playlist.
    """
    async with uow:
        playlist = await uow.playlists.get(user.id, playlist_id)

        if playlist is None:
            raise PlaylistNotFoundError()

        await uow.playlists.delete_verdict(user_id=user.id, playlist_id=playlist_id)
