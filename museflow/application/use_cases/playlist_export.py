import uuid

from museflow.application.inputs.playlist import PlaylistEntryInput
from museflow.application.mappers.track import to_track_entry_input
from museflow.application.ports.unit_of_work import UnitOfWorkPort


async def export_playlists(
    user_id: uuid.UUID,
    uow: UnitOfWorkPort,
) -> list[PlaylistEntryInput]:
    async with uow:
        # One read per playlist, as the list has no tracks: a user has a few hundred playlists at most
        playlists = [
            playlist
            for listed in await uow.playlists.get_list(user_id=user_id)
            if (playlist := await uow.playlists.get(user_id=user_id, playlist_id=listed.id)) is not None
        ]

    # The entries have the shape the import reads, so an export always imports back.
    return [
        PlaylistEntryInput(
            provider=playlist.provider,
            provider_id=playlist.provider_id,
            snapshot_id=playlist.snapshot_id,
            type=playlist.type,
            title=playlist.title,
            dominant_genre=playlist.dominant_genre,
            profile_name=playlist.profile_name,
            reasoning=playlist.reasoning,
            prompt=playlist.prompt,
            focus=playlist.focus,
            created_at=playlist.created_at,
            tracks=[to_track_entry_input(user_track) for user_track in playlist.tracks],
        )
        for playlist in playlists
    ]
