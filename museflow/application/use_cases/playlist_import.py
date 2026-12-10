import uuid
from dataclasses import dataclass
from dataclasses import replace

from museflow.application.inputs.playlist import PlaylistEntryInput
from museflow.application.inputs.track import TrackEntryInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track


@dataclass(frozen=True, kw_only=True)
class ImportPlaylistsResult:
    imported_count: int
    skipped_count: int
    tracks_created_count: int


async def import_playlists(
    user_id: uuid.UUID,
    entries: list[PlaylistEntryInput],
    uow: UnitOfWorkPort,
) -> ImportPlaylistsResult:
    # One block: the import is saved as a whole, or not at all.
    async with uow:
        playlists = await uow.playlists.get_list(user_id=user_id)
        profiles = await uow.taste_profiles.get_list(user_id=user_id)

        # A playlist already there is skipped, so importing twice adds nothing. Accepted risk: no unique key backs it,
        # so two imports at once could duplicate a playlist, but only the owner runs them, from the CLI.
        known = {(playlist.provider, playlist.provider_id) for playlist in playlists}
        entries_new = {
            key: entry for entry in entries if (key := (entry.provider, entry.provider_id)) not in known
        }.values()

        # Keyed by fingerprint: playlists share tracks, and an upsert takes each one once.
        tracks = {
            track_entry.fingerprint: _to_track(user_id, track_entry)
            for entry in entries_new
            for track_entry in entry.tracks
        }

        # Upserted, not created: the library may already hold some of them (the history, the ratings)
        track_ids, tracks_created_count = await uow.tracks.bulk_upsert(list(tracks.values()), batch_size=100)

        tracks = {fingerprint: replace(track, id=track_ids[fingerprint]) for fingerprint, track in tracks.items()}
        profile_ids = {profile.name: profile.id for profile in profiles}

        for entry in entries_new:
            await uow.playlists.create(
                Playlist(
                    user_id=user_id,
                    provider=entry.provider,
                    provider_id=entry.provider_id,
                    snapshot_id=entry.snapshot_id,
                    type=entry.type,
                    name=entry.name,
                    # The profile link survives when a profile of that name was imported first.
                    profile_id=profile_ids.get(entry.profile_name) if entry.profile_name else None,
                    reasoning=entry.reasoning,
                    prompt=entry.prompt,
                    focus=entry.focus,
                    created_at=entry.created_at,
                    tracks=[tracks[track_entry.fingerprint] for track_entry in entry.tracks],
                )
            )

    return ImportPlaylistsResult(
        imported_count=len(entries_new),
        skipped_count=len(entries) - len(entries_new),
        tracks_created_count=tracks_created_count,
    )


def _to_track(user_id: uuid.UUID, entry: TrackEntryInput) -> Track:
    return Track(
        user_id=user_id,
        name=entry.name,
        artists=entry.artists,
        album_name=entry.album_name,
        fingerprint=entry.fingerprint,
        provider_links=[
            ProviderLink(provider=link.provider, provider_id=link.provider_id) for link in entry.provider_links
        ],
        source=entry.source,
    )
