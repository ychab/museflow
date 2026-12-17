import asyncio
import io
import logging
import re
from datetime import UTC
from typing import Final

from pydantic import ValidationError

import ijson

from museflow.application.inputs.history import StreamingHistoryEntryInput
from museflow.application.inputs.history import StreamingHistoryFileStats
from museflow.application.ports.providers.history import StreamingHistoryPort
from museflow.domain.const import TRACK_NAME_MAX_LENGTH
from museflow.domain.exceptions import StreamingHistoryInvalidFormatError
from museflow.domain.exceptions import StreamingHistoryTooLargeError
from museflow.infrastructure.adapters.providers.spotify.schemas import SpotifyHistoryEntry
from museflow.infrastructure.utils.text import is_track_name_too_long

logger = logging.getLogger(__name__)


class SpotifyStreamingHistoryAdapter(StreamingHistoryPort):
    _TRACK_URI_PATTERN: Final[re.Pattern[str]] = re.compile(r"spotify:track:(?P<track_id>[0-9A-Za-z]{22})")
    # The user moved on to another track: the other ends of a short listen (paused, app closed, logged out) say
    # nothing of the track. Spotify's own `skipped` flag is set on far fewer of them.
    _SKIP_REASONS: Final[frozenset[str]] = frozenset({"fwdbtn", "backbtn"})

    @property
    def file_pattern(self) -> str:
        # Spotify exports also contain video history and account files, which must not be parsed
        return "Streaming_History_Audio_*.json"

    async def parse_file(
        self,
        content: bytes,
        min_ms_played: int,
        max_entries: int,
    ) -> tuple[list[StreamingHistoryEntryInput], StreamingHistoryFileStats]:
        return await asyncio.to_thread(
            self._parse_file_sync,
            content=content,
            min_ms_played=min_ms_played,
            max_entries=max_entries,
        )

    @classmethod
    def _parse_file_sync(
        cls,
        content: bytes,
        min_ms_played: int,
        max_entries: int,
    ) -> tuple[list[StreamingHistoryEntryInput], StreamingHistoryFileStats]:
        track_entries: list[StreamingHistoryEntryInput] = []

        items_read = 0
        items_skipped_no_timestamp = 0
        items_skipped_short_play = 0
        items_skipped_no_track_id = 0

        try:
            for item in ijson.items(io.BytesIO(content), "item"):
                items_read += 1

                entry_dto = SpotifyHistoryEntry.model_validate(item)

                if entry_dto.ts is None:
                    items_skipped_no_timestamp += 1
                    continue

                skipped = entry_dto.ms_played < min_ms_played
                if skipped and entry_dto.reason_end not in cls._SKIP_REASONS:
                    items_skipped_short_play += 1
                    continue

                uri = entry_dto.spotify_track_uri
                name = entry_dto.master_metadata_track_name
                if uri is None or not name:
                    items_skipped_no_track_id += 1
                    continue

                # The link is shared with every listener of the track: a malformed one would break their playlists
                match = cls._TRACK_URI_PATTERN.fullmatch(uri)
                if match is None:
                    items_skipped_no_track_id += 1
                    continue

                track_id = match["track_id"]
                artist = entry_dto.master_metadata_album_artist_name or ""

                album_name = entry_dto.master_metadata_album_album_name or None
                # Left out rather than the track, as an album keys no track: a risk accepted for a live recording,
                # spotted by its album too
                if is_track_name_too_long(album_name):
                    album_name = None

                # Logged, not counted: no real track has such a name, a stats field would always read 0
                if is_track_name_too_long(name, artist):
                    logger.warning(
                        f"Streaming history entry of track {track_id} skipped: a name over {TRACK_NAME_MAX_LENGTH} characters",
                        extra={"provider_id": track_id},
                    )
                    continue

                # Checked here, not once the file is read: a single one may hold enough to exhaust the memory
                if len(track_entries) >= max_entries:
                    raise StreamingHistoryTooLargeError(f"Over {max_entries} entries")

                track_entries.append(
                    StreamingHistoryEntryInput(
                        provider_id=track_id,
                        # Converted here: a date out of range once in UTC fails the file, not the save
                        played_at=entry_dto.ts.astimezone(UTC),
                        skipped=skipped,
                        name=name,
                        artist=artist,
                        album_name=album_name,
                    )
                )
        except StreamingHistoryTooLargeError:
            raise
        except ValidationError as exc:
            raise StreamingHistoryInvalidFormatError(f"Invalid streaming history file: {exc}") from exc
        # Any other error: an untrusted file may fail in ijson, or on a date out of range. Its type only: the message
        # of ijson quotes the file, and this one is logged
        except Exception as exc:
            raise StreamingHistoryInvalidFormatError(f"Invalid streaming history file: {type(exc).__name__}") from exc

        return track_entries, StreamingHistoryFileStats(
            items_read=items_read,
            items_skipped_no_timestamp=items_skipped_no_timestamp,
            items_skipped_short_play=items_skipped_short_play,
            items_skipped_no_track_id=items_skipped_no_track_id,
        )
