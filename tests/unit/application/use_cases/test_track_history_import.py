import uuid
from dataclasses import replace
from datetime import UTC
from datetime import datetime
from typing import Final
from unittest import mock

import pytest

from museflow.application.inputs.history import ImportStreamingHistoryConfigInput
from museflow.application.inputs.history import StreamingHistoryFileStats
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepStarted
from museflow.application.use_cases.track_history_import import ImportStreamingHistoryUseCase
from museflow.domain.entities.track import UserTrack
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import ProgressStep
from museflow.domain.exceptions import StreamingHistoryFilesNotFoundError
from museflow.domain.exceptions import StreamingHistoryInvalidFormatError
from museflow.domain.exceptions import StreamingHistoryTooLargeError
from museflow.domain.value_objects.track import TrackPlay

from tests.unit.factories.inputs.history import StreamingHistoryEntryFactory


class TestImportStreamingHistorySpotifyUseCase:
    PREFIX: Final[str] = "history/batch"

    @pytest.fixture(autouse=True)
    def mock_file_storage(self, mock_file_storage: mock.AsyncMock) -> mock.AsyncMock:
        mock_file_storage.list_keys.return_value = [f"{self.PREFIX}/Streaming_History_Audio_0.json"]
        mock_file_storage.get.return_value = b"[]"
        return mock_file_storage

    @pytest.fixture(autouse=True)
    def tracks_saved(self, mock_track_repository: mock.AsyncMock) -> dict[str, UserTrack]:
        """The upsert returns the tracks with the IDs of their rows, as the repository does: kept here."""
        tracks_saved: dict[str, UserTrack] = {}

        def upsert(user_tracks: list[UserTrack], batch_size: int) -> tuple[dict[str, UserTrack], int]:
            saved = {user_track.track.fingerprint: replace(user_track, id=uuid.uuid4()) for user_track in user_tracks}
            tracks_saved.update(saved)
            return saved, len(user_tracks)

        mock_track_repository.bulk_upsert.side_effect = upsert
        return tracks_saved

    @pytest.fixture
    def use_case(
        self,
        mock_uow: mock.AsyncMock,
        mock_streaming_history: mock.AsyncMock,
        mock_file_storage: mock.AsyncMock,
        mock_progress: mock.AsyncMock,
    ) -> ImportStreamingHistoryUseCase:
        return ImportStreamingHistoryUseCase(
            provider=MusicProvider.SPOTIFY,
            uow=mock_uow,
            streaming_history=mock_streaming_history,
            file_storage=mock_file_storage,
            progress=mock_progress,
        )

    async def test__tracks_built_from_file_metadata(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_track_repository: mock.AsyncMock,
        mock_streaming_history: mock.AsyncMock,
    ) -> None:
        entries = [
            StreamingHistoryEntryFactory.build(
                provider_id="track1", name="Song Name", artist="Artist Name", album_name="Album Name"
            ),
            StreamingHistoryEntryFactory.build(provider_id="track2"),
        ]
        mock_streaming_history.parse_file.return_value = (entries, StreamingHistoryFileStats())

        await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000),
        )

        upserted: list[UserTrack] = mock_track_repository.bulk_upsert.call_args.kwargs["user_tracks"]
        assert len(upserted) == 2
        upserted_by_id = {t.track.get_provider_id(MusicProvider.SPOTIFY): t for t in upserted}

        user_track1 = upserted_by_id["track1"]
        assert user_track1.user_id == user.id
        track1 = user_track1.track
        assert track1.name == "Song Name"
        assert track1.artists == ["Artist Name"]
        assert track1.album_name == "Album Name"
        assert track1.provider_links[0].provider == MusicProvider.SPOTIFY

    async def test__purge__invalid_file__nothing_deleted(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_track_repository: mock.AsyncMock,
        mock_streaming_history: mock.AsyncMock,
    ) -> None:
        mock_streaming_history.parse_file.side_effect = StreamingHistoryInvalidFormatError("Failed to parse")

        with pytest.raises(StreamingHistoryInvalidFormatError):
            await use_case.import_history(
                user=user,
                config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000, purge=True),
            )

        mock_track_repository.purge.assert_not_awaited()

    async def test__purge__too_many_entries__nothing_deleted(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_track_repository: mock.AsyncMock,
        mock_streaming_history: mock.AsyncMock,
        mock_file_storage: mock.AsyncMock,
    ) -> None:
        mock_file_storage.list_keys.return_value = [
            f"{self.PREFIX}/Streaming_History_Audio_1.json",
            f"{self.PREFIX}/Streaming_History_Audio_2.json",
        ]
        mock_streaming_history.parse_file.side_effect = [
            (StreamingHistoryEntryFactory.batch(2), StreamingHistoryFileStats()),
            StreamingHistoryTooLargeError("Over 1 entries"),
        ]

        with pytest.raises(StreamingHistoryTooLargeError, match="The export holds over 3 plays and skips"):
            await use_case.import_history(
                user=user,
                config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=3, purge=True),
            )

        # The cap is the export's: the second file gets what the first one left
        assert [call.kwargs["max_entries"] for call in mock_streaming_history.parse_file.await_args_list] == [3, 1]
        mock_track_repository.purge.assert_not_awaited()

    async def test__chunks__played_tracks_then_skipped(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_track_repository: mock.AsyncMock,
        mock_streaming_history: mock.AsyncMock,
    ) -> None:
        entries = [
            StreamingHistoryEntryFactory.build(name=name, artist="Artist", skipped=skipped)
            for name, skipped in [("A", False), ("B", True), ("C", False), ("D", True)]
        ]
        mock_streaming_history.parse_file.return_value = (entries, StreamingHistoryFileStats())
        mock_track_repository.bulk_upsert_catalog.side_effect = lambda tracks, batch_size: {
            track.fingerprint: track.id for track in tracks
        }

        await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000, batch_size=2),
        )

        # Full chunks of one kind: each size written is one more statement PostgreSQL keeps
        [played_call] = mock_track_repository.bulk_upsert.await_args_list
        [skipped_call] = mock_track_repository.bulk_upsert_catalog.await_args_list
        assert [user_track.track.name for user_track in played_call.kwargs["user_tracks"]] == ["A", "C"]
        assert [track.name for track in skipped_call.kwargs["tracks"]] == ["B", "D"]

    async def test__no_tracks_parsed__nothing_saved(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_track_repository: mock.AsyncMock,
    ) -> None:
        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000),
        )

        assert report.unique_track_ids == 0
        mock_track_repository.bulk_upsert.assert_not_called()

    async def test__invalid_file__file_named(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_streaming_history: mock.AsyncMock,
    ) -> None:
        mock_streaming_history.parse_file.side_effect = StreamingHistoryInvalidFormatError("Invalid file")

        with pytest.raises(
            StreamingHistoryInvalidFormatError, match=r"^Streaming_History_Audio_0\.json: Invalid file$"
        ):
            await use_case.import_history(
                user=user, config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000)
            )

    async def test__files__not_found(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_file_storage: mock.AsyncMock,
    ) -> None:
        mock_file_storage.list_keys.return_value = []

        with pytest.raises(
            StreamingHistoryFilesNotFoundError, match="No Streaming_History_Audio_\\*.json files found"
        ):
            await use_case.import_history(
                user=user, config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000)
            )

        mock_file_storage.list_keys.assert_awaited_once_with(user_id=user.id, prefix=self.PREFIX)

    async def test__files__none_of_the_provider(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_file_storage: mock.AsyncMock,
    ) -> None:
        mock_file_storage.list_keys.return_value = [f"{self.PREFIX}/not_json.txt"]

        with pytest.raises(StreamingHistoryFilesNotFoundError):
            await use_case.import_history(
                user=user, config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000)
            )

    async def test__files__ignores_other_files(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_file_storage: mock.AsyncMock,
        mock_streaming_history: mock.AsyncMock,
    ) -> None:
        mock_file_storage.list_keys.return_value = [
            f"{self.PREFIX}/Streaming_History_Audio_0.json",
            f"{self.PREFIX}/Streaming_History_Video_2020_2024.json",
            f"{self.PREFIX}/Userdata.json",
        ]
        mock_file_storage.get.return_value = b"[1]"

        await use_case.import_history(
            user=user, config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000)
        )

        mock_file_storage.get.assert_awaited_once_with(
            user_id=user.id, key=f"{self.PREFIX}/Streaming_History_Audio_0.json"
        )
        mock_streaming_history.parse_file.assert_awaited_once_with(
            content=b"[1]", min_ms_played=90_000, max_entries=1_000
        )

    async def test__merge_across_files__every_play_saved(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        mock_track_play_repository: mock.AsyncMock,
        mock_streaming_history: mock.AsyncMock,
        mock_file_storage: mock.AsyncMock,
        mock_progress: mock.AsyncMock,
        tracks_saved: dict[str, UserTrack],
    ) -> None:
        mock_file_storage.list_keys.return_value = [
            f"{self.PREFIX}/Streaming_History_Audio_1.json",
            f"{self.PREFIX}/Streaming_History_Audio_2.json",
        ]

        mock_streaming_history.parse_file.side_effect = [
            (
                [
                    StreamingHistoryEntryFactory.build(
                        provider_id="track_1",
                        name="Song 1",
                        artist="Artist",
                        played_at=datetime(2023, 1, 1, 10, 0, 0, tzinfo=UTC),
                    ),
                    StreamingHistoryEntryFactory.build(
                        provider_id="track_2",
                        name="Song 2",
                        artist="Artist",
                        played_at=datetime(2023, 1, 5, 10, 0, 0, tzinfo=UTC),
                    ),
                    StreamingHistoryEntryFactory.build(
                        provider_id="track_4",
                        name="Song 4",
                        artist="Artist",
                        played_at=datetime(2023, 1, 1, 10, 0, 0, tzinfo=UTC),
                    ),
                ],
                StreamingHistoryFileStats(),
            ),
            (
                [
                    StreamingHistoryEntryFactory.build(
                        provider_id="track_1",
                        name="Song 1",
                        artist="Artist",
                        played_at=datetime(2023, 1, 3, 10, 0, 0, tzinfo=UTC),
                    ),
                    StreamingHistoryEntryFactory.build(
                        provider_id="track_2",
                        name="Song 2",
                        artist="Artist",
                        played_at=datetime(2023, 1, 4, 10, 0, 0, tzinfo=UTC),
                    ),
                    StreamingHistoryEntryFactory.build(
                        provider_id="track_3",
                        name="Song 3",
                        artist="Artist",
                        played_at=datetime(2023, 1, 2, 10, 0, 0, tzinfo=UTC),
                    ),
                ],
                StreamingHistoryFileStats(),
            ),
        ]

        await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(prefix=self.PREFIX, max_entries=1_000),
        )

        plays: list[TrackPlay] = mock_track_play_repository.bulk_create.call_args.args[0]
        plays_by_provider_id = {
            user_track.track.get_provider_id(MusicProvider.SPOTIFY): sorted(
                play.played_at.day for play in plays if play.user_track_id == user_track.id
            )
            for user_track in tracks_saved.values()
        }
        # The plays of a track in both files are all saved, on the same track
        assert plays_by_provider_id == {"track_1": [1, 3], "track_2": [4, 5], "track_3": [2], "track_4": [1]}
        # The files, then the tracks found in them
        assert [call.args[0] for call in mock_progress.publish.await_args_list] == [
            StepStarted(step=ProgressStep.HISTORY_READ, total=2),
            StepAdvanced(step=ProgressStep.HISTORY_READ, done=1, total=2),
            StepAdvanced(step=ProgressStep.HISTORY_READ, done=2, total=2),
            StepDone(step=ProgressStep.HISTORY_READ),
            StepStarted(step=ProgressStep.HISTORY_SAVE, total=4),
            StepAdvanced(step=ProgressStep.HISTORY_SAVE, done=4, total=4),
            StepDone(step=ProgressStep.HISTORY_SAVE),
        ]
