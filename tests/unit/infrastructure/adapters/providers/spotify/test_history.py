import json
import logging
import re
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Final

import pytest

from museflow.domain.exceptions import StreamingHistoryInvalidFormatError
from museflow.domain.exceptions import StreamingHistoryTooLargeError
from museflow.infrastructure.adapters.providers.spotify.history import SpotifyStreamingHistoryAdapter

from tests import ASSETS_DIR

HISTORY_SCENARIOS: Final[Path] = ASSETS_DIR / "history" / "spotify" / "scenarios"


class TestSpotifyStreamingHistoryAdapter:
    @pytest.fixture
    def adapter(self) -> SpotifyStreamingHistoryAdapter:
        return SpotifyStreamingHistoryAdapter()

    def test__file_pattern__audio_history_only(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        assert adapter.file_pattern == "Streaming_History_Audio_*.json"

    async def test__parse_file__nominal(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        entries, stats = await adapter.parse_file(
            content=(HISTORY_SCENARIOS / "Streaming_History_Audio_valid_single_track.json").read_bytes(),
            min_ms_played=30_000,
            max_entries=1_000,
        )

        assert len(entries) == 1
        assert entries[0].provider_id == "abc1230000000000000000"
        assert entries[0].name == "Song Name"
        assert entries[0].artist == "Artist Name"
        assert entries[0].album_name == "Album Name"
        assert stats.items_read == 1
        assert stats.items_skipped_no_timestamp == 0
        assert stats.items_skipped_short_play == 0
        assert stats.items_skipped_no_track_id == 0

    async def test__parse_file__filter__no_timestamp(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        entries, stats = await adapter.parse_file(
            content=(HISTORY_SCENARIOS / "Streaming_History_Audio_skips_no_timestamp.json").read_bytes(),
            min_ms_played=0,
            max_entries=1_000,
        )

        assert len(entries) == 1
        assert stats.items_read == 3
        assert stats.items_skipped_no_timestamp == 2

    async def test__parse_file__filter__short_play(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        entries, stats = await adapter.parse_file(
            content=(HISTORY_SCENARIOS / "Streaming_History_Audio_skips_short_play.json").read_bytes(),
            min_ms_played=30_000,
            max_entries=1_000,
        )

        # Cut short by the next button: a skip; stopped (paused, app closed): dropped
        assert [(entry.name, entry.skipped) for entry in entries] == [
            ("Skipped By The User", True),
            ("Valid Track", False),
        ]
        assert stats.items_read == 3
        assert stats.items_skipped_short_play == 1

    async def test__parse_file__filter__no_track_id(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        entries, stats = await adapter.parse_file(
            content=(HISTORY_SCENARIOS / "Streaming_History_Audio_skips_no_track_id.json").read_bytes(),
            min_ms_played=0,
            max_entries=1_000,
        )

        assert len(entries) == 1
        assert stats.items_read == 3
        assert stats.items_skipped_no_track_id == 2

    async def test__parse_file__filter__non_track_uri(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        entries, stats = await adapter.parse_file(
            content=(HISTORY_SCENARIOS / "Streaming_History_Audio_skips_invalid_uri.json").read_bytes(),
            min_ms_played=0,
            max_entries=1_000,
        )

        assert len(entries) == 1
        assert entries[0].provider_id == "realtrackid00000000000"
        assert stats.items_skipped_no_track_id == 2

    @pytest.mark.parametrize("field", ["master_metadata_track_name", "master_metadata_album_artist_name"])
    async def test__parse_file__filter__name_too_long(
        self,
        field: str,
        adapter: SpotifyStreamingHistoryAdapter,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        item = {
            "ts": "2024-01-01T00:00:00Z",
            "ms_played": 60_000,
            "spotify_track_uri": "spotify:track:abc1230000000000000000",
            "master_metadata_track_name": "Song Name",
            "master_metadata_album_artist_name": "Artist Name",
            "master_metadata_album_album_name": "Album Name",
        }
        too_long = {**item, "spotify_track_uri": "spotify:track:def4560000000000000000", field: "a" * 513}

        with caplog.at_level(logging.WARNING):
            entries, stats = await adapter.parse_file(
                content=json.dumps([item, too_long]).encode(), min_ms_played=0, max_entries=1_000
            )

        assert [entry.provider_id for entry in entries] == ["abc1230000000000000000"]
        assert stats.items_read == 2
        assert caplog.messages == [
            "Streaming history entry of track def4560000000000000000 skipped: a name over 512 characters"
        ]

    @pytest.mark.parametrize("track_id", ["", "a" * 21, "a" * 23, "a" * 21 + "/", "a" * 22 + "\n"])
    async def test__parse_file__filter__track_id_malformed(
        self,
        track_id: str,
        adapter: SpotifyStreamingHistoryAdapter,
    ) -> None:
        item = {
            "ts": "2024-01-01T00:00:00Z",
            "ms_played": 60_000,
            "spotify_track_uri": f"spotify:track:{track_id}",
            "master_metadata_track_name": "Song Name",
            "master_metadata_album_artist_name": "Artist Name",
        }

        entries, stats = await adapter.parse_file(
            content=json.dumps([item]).encode(), min_ms_played=0, max_entries=1_000
        )

        assert entries == []
        assert stats.items_skipped_no_track_id == 1

    async def test__parse_file__album_too_long__left_out(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        item = {
            "ts": "2024-01-01T00:00:00Z",
            "ms_played": 60_000,
            "spotify_track_uri": "spotify:track:abc1230000000000000000",
            "master_metadata_track_name": "Song Name",
            "master_metadata_album_artist_name": "Artist Name",
            "master_metadata_album_album_name": "a" * 513,
        }

        entries, _ = await adapter.parse_file(content=json.dumps([item]).encode(), min_ms_played=0, max_entries=1_000)

        assert [(entry.provider_id, entry.album_name) for entry in entries] == [("abc1230000000000000000", None)]

    async def test__parse_file__duplicate_tracks_all_kept(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        entries, stats = await adapter.parse_file(
            content=(HISTORY_SCENARIOS / "Streaming_History_Audio_duplicate_track_ids.json").read_bytes(),
            min_ms_played=0,
            max_entries=1_000,
        )

        assert len(entries) == 3
        assert all(entry.provider_id == "dup1000000000000000000" for entry in entries)
        assert {entry.played_at for entry in entries} == {
            datetime(2023, 1, 2, 10, 0, 0, tzinfo=UTC),
            datetime(2023, 1, 3, 10, 0, 0, tzinfo=UTC),
            datetime(2023, 1, 1, 10, 0, 0, tzinfo=UTC),
        }
        assert stats.items_read == 3

    async def test__parse_file__invalid_json(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        content = b'[{"master_metadata_track_name": "Song Name" "ms_played": 60000}]'

        with pytest.raises(StreamingHistoryInvalidFormatError, match="Invalid streaming history file") as exc_info:
            await adapter.parse_file(content=content, min_ms_played=0, max_entries=1_000)

        # ijson quotes the file around the error, and this message is logged
        assert "Song Name" not in str(exc_info.value)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("ts", "not a date"),
            ("ts", "2024-01-01T00:00:00"),
            ("ts", "0001-01-01T00:00:00+05:00"),
            ("ts", "9999-12-31T23:59:59-05:00"),
            ("ms_played", "a minute"),
            # Strict: a lax integer would expand a float of a huge exponent into as many digits
            ("ms_played", 1e300),
            ("spotify_track_uri", ["spotify:track:abc1230000000000000000"]),
            ("master_metadata_track_name", ["Song Name"]),
            ("master_metadata_track_name", {"name": "Song Name"}),
            ("master_metadata_album_artist_name", ["Artist Name"]),
            ("master_metadata_album_artist_name", {"name": "Artist Name"}),
            ("master_metadata_album_album_name", ["Album Name"]),
            ("master_metadata_album_album_name", {"name": "Album Name"}),
        ],
    )
    async def test__parse_file__invalid_field(
        self,
        field: str,
        value: object,
        adapter: SpotifyStreamingHistoryAdapter,
    ) -> None:
        item = {
            "ts": "2024-01-01T00:00:00Z",
            "ms_played": 60_000,
            "spotify_track_uri": "spotify:track:abc1230000000000000000",
            "master_metadata_track_name": "Song Name",
            "master_metadata_album_artist_name": "Artist Name",
            "master_metadata_album_album_name": "Album Name",
            field: value,
        }

        with pytest.raises(StreamingHistoryInvalidFormatError) as exc_info:
            await adapter.parse_file(content=json.dumps([item]).encode(), min_ms_played=0, max_entries=1_000)

        # The error is logged: it never tells what the user listened to
        assert "input_value" not in str(exc_info.value)

    @pytest.mark.parametrize(
        ("content", "cause"),
        [
            # Crashed the process
            (b'[{"ms_played": ' + b"1" * 4_301 + b"}]", "integer overflow"),
            (b'[{"ms_played": 1e999999999}]', "floating point\\) overflow"),
            # Took about 1 GB; in a field the entry ignores, so the nesting alone fails the file
            (b'[{"other": ' + b"[" * 20_000 + b"]" * 20_000 + b"}]", "Nested over"),
            (b'{"ms_played": 60000}', "Not a JSON array"),
        ],
        ids=["integer_too_large", "float_too_large", "nested_too_deep", "not_an_array"],
    )
    async def test__parse_file__untrusted_content__refused(
        self,
        content: bytes,
        cause: str,
        adapter: SpotifyStreamingHistoryAdapter,
    ) -> None:
        # Refused by the parser, before an entry is validated: the worker stays alive
        with pytest.raises(StreamingHistoryInvalidFormatError) as exc_info:
            await adapter.parse_file(content=content, min_ms_played=0, max_entries=1_000)

        assert re.search(cause, str(exc_info.value.__cause__))

    async def test__parse_file__max_entries(self, adapter: SpotifyStreamingHistoryAdapter) -> None:
        content = (HISTORY_SCENARIOS / "Streaming_History_Audio_duplicate_track_ids.json").read_bytes()

        entries, _ = await adapter.parse_file(content=content, min_ms_played=0, max_entries=3)
        assert len(entries) == 3

        with pytest.raises(StreamingHistoryTooLargeError):
            await adapter.parse_file(content=content, min_ms_played=0, max_entries=2)
