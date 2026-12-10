import uuid

from museflow.application.inputs.playlist import PlaylistEntryInput
from museflow.application.mappers.track import to_track_entry_input
from museflow.application.ports.unit_of_work import UnitOfWorkPort


async def export_playlists(
    user_id: uuid.UUID,
    uow: UnitOfWorkPort,
) -> list[PlaylistEntryInput]:
    async with uow:
        profiles = await uow.taste_profiles.get_list(user_id=user_id)
        # One read per playlist, as the list has no tracks: a user has a few hundred playlists at most
        playlists = [
            playlist
            for listed in await uow.playlists.get_list(user_id=user_id)
            if (playlist := await uow.playlists.get(user_id=user_id, playlist_id=listed.id)) is not None
        ]

    profile_names = {profile.id: profile.name for profile in profiles}

    # The entries have the shape the import reads, so an export always imports back.
    return [
        PlaylistEntryInput(
            provider=playlist.provider,
            provider_id=playlist.provider_id,
            snapshot_id=playlist.snapshot_id,
            type=playlist.type,
            name=playlist.name,
            profile_name=profile_names.get(playlist.profile_id) if playlist.profile_id else None,
            reasoning=playlist.reasoning,
            prompt=playlist.prompt,
            focus=playlist.focus,
            created_at=playlist.created_at,
            tracks=[to_track_entry_input(user_track) for user_track in playlist.tracks],
        )
        for playlist in playlists
    ]
