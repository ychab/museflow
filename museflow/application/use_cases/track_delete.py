import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource


class DeleteTracksUseCase:
    """Deletes a user's tracks; with a provider, every step only targets that provider's tracks and unlinks it.

    A track still linked to another provider is kept; only the tracks left with no link are deleted.
    """

    def __init__(self, user_id: uuid.UUID, provider: MusicProvider | None, uow: UnitOfWorkPort) -> None:
        self._user_id = user_id
        self._provider = provider
        self._uow = uow

    async def find(
        self,
        artist: str | None,
        name: str | None,
        source: TrackSource | None,
        user_track_id: uuid.UUID | None = None,
    ) -> list[UserTrack]:
        """Lists the tracks matching the filters, sorted by name, so the caller can confirm before passing them to
        `delete`.

        The artist and the name match a part of the primary artist and of the name, ignoring case: show the tracks
        found before deleting them.
        """
        async with self._uow as uow:
            tracks = await uow.tracks.search(
                user_id=self._user_id,
                provider=self._provider,
                artist=artist,
                name=name,
                source=source,
                user_track_id=user_track_id,
            )

        return tracks

    async def delete(self, user_track_ids: list[uuid.UUID]) -> int:
        async with self._uow as uow:
            if self._provider is not None:
                orphan_ids = await uow.tracks.unlink_provider(
                    user_id=self._user_id,
                    provider=self._provider,
                    user_track_ids=user_track_ids,
                )
                return await uow.tracks.delete(user_id=self._user_id, user_track_ids=orphan_ids)

            return await uow.tracks.delete(user_id=self._user_id, user_track_ids=user_track_ids)

    async def purge(self) -> int:
        async with self._uow as uow:
            if self._provider is not None:
                orphan_ids = await uow.tracks.unlink_provider(user_id=self._user_id, provider=self._provider)
                return await uow.tracks.delete(user_id=self._user_id, user_track_ids=orphan_ids)

            return await uow.tracks.purge(user_id=self._user_id)
