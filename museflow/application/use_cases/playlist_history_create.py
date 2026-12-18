from collections import defaultdict
from dataclasses import dataclass
from dataclasses import replace
from datetime import UTC
from datetime import datetime

from museflow.application.inputs.playlist import CreateHistoryPlaylistConfigInput
from museflow.application.ports.providers.library import ProviderLibraryPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.track import UserTrack
from museflow.domain.entities.user import User
from museflow.domain.enums import PlaylistHistoryOrderBy
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import SortOrder
from museflow.domain.enums import TrackOrderBy
from museflow.domain.enums import TrackSource
from museflow.domain.exceptions import PlaylistNoTracksError
from museflow.domain.utils.stats import compute_dominant_genre


@dataclass(frozen=True, kw_only=True)
class CreateHistoryPlaylistResult:
    playlist: Playlist | None
    tracks: list[UserTrack]


async def create_history_playlist(
    user: User,
    config: CreateHistoryPlaylistConfigInput,
    uow: UnitOfWorkPort,
    provider_library: ProviderLibraryPort | None,
) -> CreateHistoryPlaylistResult:
    if provider_library is None and not config.dry_run:
        raise ValueError("provider_library is required unless config.dry_run is set")

    async with uow:
        exclude_ids = None
        if not config.allow_duplicate:
            exclude_ids = list(await uow.playlists.get_user_track_ids(user.id, type=PlaylistType.HISTORY))

        tracks = await uow.tracks.get_list(
            user_id=user.id,
            source=TrackSource.HISTORY,
            min_score=config.score_min,
            max_score=config.score_max,
            artist_name=config.artist_name,
            genres=config.genres or None,
            moods=config.moods or None,
            locales=config.locales or None,
            played_first_min=config.played_first_min,
            played_first_max=config.played_first_max,
            played_last_min=config.played_last_min,
            played_last_max=config.played_last_max,
            exclude_ids=exclude_ids,
            order=[(TrackOrderBy(config.sort_by.value), SortOrder.DESC)],
            limit=config.limit,
        )

    if not tracks:
        raise PlaylistNoTracksError()

    if config.group_by_artists:
        groups: dict[str, list[UserTrack]] = defaultdict(list)

        for user_track in tracks:
            groups[user_track.track.primary_artist].append(user_track)

        def artist_sort_key(group_tracks: list[UserTrack]) -> float:
            if config.sort_by == PlaylistHistoryOrderBy.SCORE:
                scores = [t.score for t in group_tracks if t.score is not None]
                return float(max(scores)) if scores else -1.0
            return float(max(t.played_count for t in group_tracks))

        sorted_groups = sorted(groups.values(), key=artist_sort_key, reverse=True)
        tracks = [user_track for group in sorted_groups for user_track in group]

    if config.dry_run:
        return CreateHistoryPlaylistResult(playlist=None, tracks=tracks)

    name_prefix = "[MF] - History"
    name_suffix = (
        config.name_suffix if config.name_suffix is not None else datetime.now(UTC).isoformat(timespec="seconds")
    )

    playlist = await provider_library.create_playlist(  # type: ignore[union-attr]
        name=f"{name_prefix} - {name_suffix}",
        type=PlaylistType.HISTORY,
        tracks=[user_track.track for user_track in tracks],
    )

    # The broadest genre comes first in a track's genres
    dominant_genre = compute_dominant_genre([ut.track.genres[0] for ut in tracks if ut.track.genres])

    async with uow:
        playlist = await uow.playlists.create(
            replace(playlist, tracks=tracks, dominant_genre=dominant_genre, job_id=config.job_id)
        )

    return CreateHistoryPlaylistResult(playlist=playlist, tracks=tracks)
