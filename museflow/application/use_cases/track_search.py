import uuid

from museflow.application.outputs.pagination import CursorPage
from museflow.application.outputs.pagination import TrackPageKey
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.track import UserTrack
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource


async def search_tracks(
    user_id: uuid.UUID,
    provider: MusicProvider,
    artist: str | None,
    name: str | None,
    source: TrackSource | None,
    after: TrackPageKey | None,
    limit: int,
    uow: UnitOfWorkPort,
) -> CursorPage[UserTrack, TrackPageKey]:
    """One page of the user's tracks matching the filters, sorted by name: pass its `next_key` back for the next one.

    A track added or deleted between two pages shifts none of them: a page starts after the key of the last track
    read, not after a count of tracks.
    """
    async with uow:
        # One more than asked: it tells whether a next page exists, without counting the rest
        tracks = await uow.tracks.search(
            user_id=user_id,
            provider=provider,
            artist=artist,
            name=name,
            source=source,
            after=after,
            limit=limit + 1,
        )

    if len(tracks) <= limit:
        return CursorPage(items=tracks)

    last = tracks[limit - 1]
    return CursorPage(items=tracks[:limit], next_key=TrackPageKey(name=last.track.name, id=last.id))
