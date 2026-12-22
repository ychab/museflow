import logging
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase

from museflow.application.inputs.history import ImportStreamingHistoryConfigInput
from museflow.application.inputs.history import StreamingHistoryEntryInput
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepStarted
from museflow.application.ports.progress import ProgressPort
from museflow.application.ports.providers.history import ProviderStreamingHistoryPort
from museflow.application.ports.storage import FileStoragePort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.track import ProviderLink
from museflow.domain.entities.track import Track
from museflow.domain.entities.track import UserTrack
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import StreamingHistoryFilesNotFoundError
from museflow.domain.exceptions import StreamingHistoryInvalidFormatError
from museflow.domain.exceptions import StreamingHistoryTooLargeError
from museflow.domain.utils.text import generate_fingerprint
from museflow.domain.value_objects.track import TrackPlay
from museflow.domain.value_objects.track import TrackSkip

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class ImportStreamingHistoryReport:
    items_read: int = 0
    items_skipped_no_timestamp: int = 0
    items_skipped_short_play: int = 0
    items_skipped_no_track_id: int = 0

    unique_track_ids: int = 0

    tracks_already_known: int = 0
    plays_total: int = 0
    plays_created: int = 0  # plays not saved yet: 0 on a re-import of the same files
    skips_total: int = 0
    skips_created: int = 0  # as plays_created

    tracks_created: int = 0
    tracks_purged: int = 0


class ImportStreamingHistoryUseCase:
    """Imports a user's streaming history from the files of a provider's export.

    No call to the provider: the files hold what a track needs. They are left in the storage: the caller deletes them.
    """

    def __init__(
        self,
        provider: MusicProvider,
        uow: UnitOfWorkPort,
        streaming_history: ProviderStreamingHistoryPort,
        file_storage: FileStoragePort,
        progress: ProgressPort,
    ) -> None:
        self._provider = provider
        self._uow = uow
        self._streaming_history = streaming_history
        self._file_storage = file_storage
        self._progress = progress

    async def import_history(
        self,
        user: User,
        config: ImportStreamingHistoryConfigInput,
    ) -> ImportStreamingHistoryReport:
        # The export also holds files of other kinds: only the provider's streaming history files are read
        pattern = self._streaming_history.file_pattern
        keys = [
            key
            for key in await self._file_storage.list_keys(user_id=user.id, prefix=config.prefix)
            if fnmatchcase(self._file_name(key), pattern)
        ]
        if not keys:
            raise StreamingHistoryFilesNotFoundError(f"No {pattern} files found under: {config.prefix}")

        # By fingerprint: two provider IDs of one song (a single and its album version) make one track, with the
        # plays of both and the metadata of the first seen.
        track_metadata: dict[str, StreamingHistoryEntryInput] = {}
        track_play_times: dict[str, list[datetime]] = {}
        track_skip_times: dict[str, list[datetime]] = {}
        entries_count = 0
        items_read = items_skipped_no_timestamp = items_skipped_short_play = items_skipped_no_track_id = 0

        await self._progress.publish(StepStarted(step=ProgressStep.HISTORY_READ, total=len(keys)))

        for files_done, key in enumerate(keys, start=1):
            content = await self._file_storage.get(user_id=user.id, key=key)

            try:
                entries, stats = await self._streaming_history.parse_file(
                    content=content,
                    min_ms_played=config.min_ms_played,
                    max_entries=config.max_entries - entries_count,
                )
            except StreamingHistoryInvalidFormatError as e:
                raise StreamingHistoryInvalidFormatError(f"{self._file_name(key)}: {e}") from e
            except StreamingHistoryTooLargeError as e:
                raise StreamingHistoryTooLargeError(
                    f"The export holds over {config.max_entries} plays and skips"
                ) from e

            for entry in entries:
                fp = generate_fingerprint(name=entry.name, artist_names=[entry.artist])
                track_metadata.setdefault(fp, entry)
                times = track_skip_times if entry.skipped else track_play_times
                times.setdefault(fp, []).append(entry.played_at)

            entries_count += len(entries)
            items_read += stats.items_read
            items_skipped_no_timestamp += stats.items_skipped_no_timestamp
            items_skipped_short_play += stats.items_skipped_short_play
            items_skipped_no_track_id += stats.items_skipped_no_track_id
            await self._progress.publish(
                StepAdvanced(step=ProgressStep.HISTORY_READ, done=files_done, total=len(keys))
            )

        await self._progress.publish(StepDone(step=ProgressStep.HISTORY_READ))

        # Only the played tracks join the library; the skipped ones only the catalog, so that their skips point to it
        unique_fingerprints = set(track_play_times.keys())
        logger.debug(f"Collected {len(unique_fingerprints)} unique fingerprints.")

        # Purge only once every file is parsed: a malformed file then aborts the import before anything is deleted.
        tracks_purged = 0
        if config.purge:
            async with self._uow as uow:
                tracks_purged = await uow.tracks.purge(user_id=user.id, provider=self._provider)
                # Every skip, whatever the provider: a skip has no provider of its own, and only Spotify exports one
                await uow.track_skips.purge(user_id=user.id)
            logger.debug("History tracks purged.")

        # Known tracks too: their new plays and skips need the ID each one is saved under
        logger.debug(f"Upserting {len(track_metadata)} tracks, their plays and skips, from file metadata.")
        tracks_created = plays_created = skips_created = 0
        # The played tracks, then those only skipped: chunks mixing both would each write another number of rows, so
        # another SQL text, which PostgreSQL keeps in memory
        fingerprints = sorted(track_metadata, key=lambda fp: (fp not in track_play_times, fp))

        await self._progress.publish(StepStarted(step=ProgressStep.HISTORY_SAVE, total=len(fingerprints)))

        for offset in range(0, len(fingerprints), config.batch_size):
            chunk_tracks = {
                fp: Track(
                    provider_links=[ProviderLink(provider=self._provider, provider_id=track_metadata[fp].provider_id)],
                    name=track_metadata[fp].name,
                    artists=[track_metadata[fp].artist],
                    album_name=track_metadata[fp].album_name,
                )
                for fp in fingerprints[offset : offset + config.batch_size]
            }

            # One block per step of a chunk: an interrupted import keeps the chunks already saved, each with its plays
            # and skips.
            tracks_saved: dict[str, UserTrack] = {}
            played_fps = [fp for fp in chunk_tracks if fp in track_play_times]
            if played_fps:
                async with self._uow as uow:
                    tracks_saved, created = await uow.tracks.bulk_upsert(
                        user_tracks=[UserTrack(user_id=user.id, track=chunk_tracks[fp]) for fp in played_fps],
                        batch_size=config.batch_size,
                    )
                    plays_created += await uow.track_plays.bulk_create(
                        [
                            TrackPlay(user_track_id=user_track.id, played_at=played_at)
                            for fp, user_track in tracks_saved.items()
                            for played_at in track_play_times[fp]
                        ]
                    )

                tracks_created += created

            # A block of its own: each block writes to the shared catalog in one statement, in fingerprint order, so
            # that two imports never lock its rows in opposite orders.
            skipped_fps = [fp for fp in chunk_tracks if fp in track_skip_times]
            if skipped_fps:
                # A played track is saved already: only the tracks never played go to the catalog
                track_ids = {fp: tracks_saved[fp].track.id for fp in skipped_fps if fp in tracks_saved}
                catalog_fps = [fp for fp in skipped_fps if fp not in tracks_saved]

                async with self._uow as uow:
                    if catalog_fps:
                        track_ids |= await uow.tracks.bulk_upsert_catalog(
                            tracks=[chunk_tracks[fp] for fp in catalog_fps], batch_size=config.batch_size
                        )
                    skips_created += await uow.track_skips.bulk_create(
                        [
                            TrackSkip(user_id=user.id, track_id=track_ids[fp], skipped_at=skipped_at)
                            for fp in skipped_fps
                            for skipped_at in track_skip_times[fp]
                        ]
                    )

            tracks_done = min(offset + config.batch_size, len(fingerprints))
            await self._progress.publish(
                StepAdvanced(step=ProgressStep.HISTORY_SAVE, done=tracks_done, total=len(fingerprints))
            )

        await self._progress.publish(StepDone(step=ProgressStep.HISTORY_SAVE))

        return ImportStreamingHistoryReport(
            items_read=items_read,
            items_skipped_no_timestamp=items_skipped_no_timestamp,
            items_skipped_short_play=items_skipped_short_play,
            items_skipped_no_track_id=items_skipped_no_track_id,
            unique_track_ids=len(unique_fingerprints),
            tracks_already_known=len(unique_fingerprints) - tracks_created,
            plays_created=plays_created,
            plays_total=sum(len(v) for v in track_play_times.values()),
            skips_created=skips_created,
            skips_total=sum(len(v) for v in track_skip_times.values()),
            tracks_created=tracks_created,
            tracks_purged=tracks_purged,
        )

    @staticmethod
    def _file_name(key: str) -> str:
        return key.rsplit("/", 1)[-1]
