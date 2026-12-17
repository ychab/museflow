import io
import json
import uuid
from collections.abc import Awaitable
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.inputs.history import ImportStreamingHistoryConfigInput
from museflow.application.ports.repositories.track import TrackRepository
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_history_import import ImportStreamingHistoryReport
from museflow.application.use_cases.track_history_import import ImportStreamingHistoryUseCase
from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import MusicProvider
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import TrackSkipModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.progress.rich import RichProgressAdapter
from museflow.infrastructure.adapters.providers.spotify.history import SpotifyStreamingHistoryAdapter
from museflow.infrastructure.adapters.storage.local import LocalFileStorage

from tests import ASSETS_DIR
from tests.integration.factories.models.track import TrackSkipModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory

HISTORY_DIR: Final[Path] = ASSETS_DIR / "history" / "spotify" / "samples"
REIMPORT_HISTORY_DIR: Final[Path] = ASSETS_DIR / "history" / "spotify" / "reimport"

type HistoryUploader = Callable[[Path], Awaitable[str]]


class TestImportStreamingHistorySpotifyUseCase:
    @pytest.fixture
    def sample_fingerprints(self) -> dict[str, str]:
        # Fingerprints computed via generate_fingerprint(name, [artist]):
        # Streaming_History_Audio_2017_2018.json: "No Type"/"Rae Sremmurd", "This Could Be Us"/"Rae Sremmurd"
        # Streaming_History_Audio_2023_2024.json: "M.I.A"/"Kombo the X Writer", "No le hables de amor"/"BENGOCHEA"
        return {
            "6wb6zxkNTBtcYVkXcvNyJp": "no type|rae sremmurd",
            "76v0OHTbZGeOZYmaLtEDhQ": "this could be us|rae sremmurd",
            "5BuWeANxxuVOZdTCgnaOnp": "mia|kombo the x writer",
            "4BqYFb5LHhRmmTDsPyUmQg": "no le hables de amor|bengochea",
        }

    @pytest.fixture
    def track_ids(self, sample_fingerprints: dict[str, str]) -> list[str]:
        return list(sample_fingerprints.keys())

    @pytest.fixture
    def upload(self, user: User, file_storage: LocalFileStorage) -> HistoryUploader:
        """Puts the files of an export directory into the user's storage, as an upload does; returns their prefix."""

        async def put_files(directory: Path) -> str:
            prefix = f"history/{uuid.uuid4()}"

            for path in sorted(directory.iterdir()):
                await file_storage.put(user_id=user.id, key=f"{prefix}/{path.name}", content=path.read_bytes())

            return prefix

        return put_files

    @pytest.fixture
    def use_case(
        self,
        uow: UnitOfWorkPort,
        spotify_streaming_history: SpotifyStreamingHistoryAdapter,
        file_storage: LocalFileStorage,
        progress: RichProgressAdapter,
    ) -> ImportStreamingHistoryUseCase:
        return ImportStreamingHistoryUseCase(
            provider=MusicProvider.SPOTIFY,
            uow=uow,
            streaming_history=spotify_streaming_history,
            file_storage=file_storage,
            progress=progress,
        )

    async def test__nominal(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        upload: HistoryUploader,
        progress_output: io.StringIO,
    ) -> None:
        """
        Streaming_History_Audio_2017-2018_1.json : read=3, skips=1, skip_uri=0 → 2 ids
        Streaming_History_Audio_2023-2024_11.json: read=3, skips=1, skip_uri=0 → 2 ids
        Total: read=6, skips=2 (cut short by the next button), skip_uri=0, unique_track_ids=4
        A batch size of 3 saves the 6 tracks, 4 played and 2 skipped, in 2 chunks: tracks_created sums the played.
        """
        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(
                prefix=await upload(HISTORY_DIR),
                max_entries=1_000,
                min_ms_played=30_000,
                batch_size=3,
            ),
        )

        assert report == ImportStreamingHistoryReport(
            items_read=6,
            items_skipped_no_timestamp=0,
            items_skipped_short_play=0,
            items_skipped_no_track_id=0,
            unique_track_ids=4,
            tracks_already_known=0,
            plays_total=4,
            plays_created=4,
            skips_total=2,
            skips_created=2,
            tracks_created=4,
            tracks_purged=0,
        )
        output = progress_output.getvalue()
        assert "✓ Files read          2 file(s)" in output
        assert "✓ Tracks saved        6 track(s)" in output

    async def test__purge(
        self,
        async_session_db: AsyncSession,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        upload: HistoryUploader,
    ) -> None:
        # Create 3 HISTORY tracks for the user to purge.
        tracks = await UserTrackModelFactory.create_batch_async(
            size=3,
            user_id=user.id,
        )
        track_ids = [track.id for track in tracks]
        # No second provider exists yet: a raw link stands for one, which the entity can't load
        other_db = await UserTrackModelFactory.create_async(
            user_id=user.id, provider_links=[{"provider": "other", "provider_id": "other-id"}]
        )
        skip_db = await TrackSkipModelFactory.create_async(
            user_id=user.id, track_id=tracks[0].track_id, skipped_at=datetime(2000, 1, 1, tzinfo=UTC)
        )

        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(
                prefix=await upload(HISTORY_DIR),
                max_entries=1_000,
                min_ms_played=30_000,
                purge=True,
            ),
        )

        assert report == ImportStreamingHistoryReport(
            items_read=6,
            items_skipped_no_timestamp=0,
            items_skipped_short_play=0,
            items_skipped_no_track_id=0,
            unique_track_ids=4,
            tracks_already_known=0,
            plays_total=4,
            plays_created=4,
            skips_total=2,
            skips_created=2,
            tracks_created=4,
            tracks_purged=3,
        )

        stmt = select(UserTrackModel.id).where(UserTrackModel.id.in_([*track_ids, other_db.id]))
        assert (await async_session_db.execute(stmt)).scalars().all() == [other_db.id]
        assert await async_session_db.scalar(select(TrackSkipModel.id).where(TrackSkipModel.id == skip_db.id)) is None

    async def test__purge__nul_in_names__stripped(
        self,
        async_session_db: AsyncSession,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        file_storage: LocalFileStorage,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id)
        item = {
            "ts": "2024-01-01T00:00:00Z",
            "ms_played": 180_000,
            "spotify_track_uri": "spotify:track:abc1230000000000000000",
            "master_metadata_track_name": "Song\x00 Name",
            "master_metadata_album_artist_name": "Artist\x00 Name",
            "master_metadata_album_album_name": "Album\x00 Name",
        }
        await file_storage.put(
            user_id=user.id, key="history/nul/Streaming_History_Audio_0.json", content=json.dumps([item]).encode()
        )

        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(prefix="history/nul", max_entries=1_000, purge=True),
        )

        assert report.tracks_purged == 1
        assert report.tracks_created == 1
        stmt = select(TrackModel).join(UserTrackModel).where(UserTrackModel.user_id == user.id)
        track_db = (await async_session_db.execute(stmt)).scalar_one()
        assert track_db.name == "Song Name"
        assert track_db.artists == ["Artist Name"]
        assert track_db.album_name == "Album Name"

    async def test__known_tracks__plays_added(
        self,
        user: User,
        track_repository: TrackRepository,
        async_session_db: AsyncSession,
        sample_fingerprints: dict[str, str],
        track_ids: list[str],
        use_case: ImportStreamingHistoryUseCase,
        upload: HistoryUploader,
    ) -> None:
        expected_played_at = {
            track_ids[0]: datetime(2017, 1, 10, 12, 34, 10, tzinfo=UTC),
            track_ids[1]: datetime(2017, 1, 10, 12, 36, 36, tzinfo=UTC),
            track_ids[2]: datetime(2023, 4, 15, 10, 50, 44, tzinfo=UTC),
            track_ids[3]: datetime(2023, 4, 15, 10, 53, 18, tzinfo=UTC),
        }
        old_played_at = datetime(2000, 1, 1, tzinfo=UTC)

        # Create tracks with fingerprints matching the history files so they are recognised as known.
        for provider_id, fingerprint in sample_fingerprints.items():
            await UserTrackModelFactory.create_async(
                user_id=user.id,
                provider_links=[{"provider": MusicProvider.SPOTIFY.value, "provider_id": provider_id}],
                fingerprint=fingerprint,
                played_count=1,
                played_at_last=old_played_at,
            )

        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(
                prefix=await upload(HISTORY_DIR),
                max_entries=1_000,
                min_ms_played=30_000,
            ),
        )

        assert report.tracks_already_known == 4
        assert report.tracks_created == 0
        assert report.plays_created == 4

        tracks = await track_repository.get_list(user_id=user.id)
        tracks_by_provider_id = {
            user_track.track.get_provider_id(MusicProvider.SPOTIFY): user_track for user_track in tracks
        }
        for track_id, expected in expected_played_at.items():
            user_track = tracks_by_provider_id[track_id]
            # The earlier play is kept, the imported one added
            assert (user_track.played_count, user_track.played_at_first, user_track.played_at_last) == (
                2,
                old_played_at,
                expected,
            ), f"Wrong play data for {track_id}"

        played_counts = await async_session_db.scalars(
            select(UserTrackModel.played_count).where(UserTrackModel.user_id == user.id)
        )
        # The kept count grows by the new plays
        assert list(played_counts) == [2, 2, 2, 2]

    async def test__track_of_another_user__shared(
        self,
        user: User,
        uow: UnitOfWorkPort,
        use_case: ImportStreamingHistoryUseCase,
        upload: HistoryUploader,
    ) -> None:
        other = await UserTrackModelFactory.create_entity_async(
            fingerprint="no type|rae sremmurd",
            name="No Type (Remastered)",
            genres=["hip-hop"],
            score=9,
            played_count=3,
        )

        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(
                prefix=await upload(HISTORY_DIR), max_entries=1_000, min_ms_played=30_000
            ),
        )

        # New to the user, though already in the catalog
        assert (report.tracks_created, report.tracks_already_known) == (4, 0)
        async with uow:
            [shared] = await uow.tracks.get_list(user_id=user.id, titles=["no type"])
            [other_after] = await uow.tracks.get_list(user_id=other.user_id)
        assert shared.track.id == other.track.id
        assert (shared.track.name, shared.track.genres) == ("No Type (Remastered)", [GenreTag.HIP_HOP])
        # Each listener keeps their own plays and rating
        assert (shared.played_count, shared.score) == (1, None)
        assert (other_after.played_count, other_after.score) == (3, 9)

    async def test__reimport__plays_not_doubled(
        self,
        user: User,
        use_case: ImportStreamingHistoryUseCase,
        upload: HistoryUploader,
        track_repository: TrackRepository,
        async_session_db: AsyncSession,
    ) -> None:
        config = ImportStreamingHistoryConfigInput(
            prefix=await upload(REIMPORT_HISTORY_DIR), max_entries=1_000, min_ms_played=0
        )

        first_report = await use_case.import_history(user=user, config=config)
        assert first_report.tracks_created == 1
        [track] = await track_repository.get_list(user_id=user.id)
        assert track.played_count == 3

        second_report = await use_case.import_history(user=user, config=config)
        assert second_report.tracks_already_known == 1
        assert second_report.tracks_created == 0
        assert second_report.plays_created == 0
        [track] = await track_repository.get_list(user_id=user.id)
        assert track.played_count == 3

        # The plays skipped as already saved leave the kept count as it was
        played_count = await async_session_db.scalar(
            select(UserTrackModel.played_count).where(UserTrackModel.id == track.id)
        )
        assert played_count == 3

    async def test__skips__catalog_only__not_doubled(
        self,
        user: User,
        track_repository: TrackRepository,
        async_session_db: AsyncSession,
        use_case: ImportStreamingHistoryUseCase,
        upload: HistoryUploader,
    ) -> None:
        # 2 by chunk: the last one holds only the 2 skipped tracks
        config = ImportStreamingHistoryConfigInput(
            prefix=await upload(HISTORY_DIR), max_entries=1_000, min_ms_played=30_000, batch_size=2
        )

        first_report = await use_case.import_history(user=user, config=config)
        second_report = await use_case.import_history(user=user, config=config)

        assert (first_report.skips_created, second_report.skips_total, second_report.skips_created) == (2, 2, 0)
        # The skipped tracks join the catalog, never the library
        library = await track_repository.get_list(user_id=user.id)
        assert {user_track.track.fingerprint for user_track in library} == {
            "no type|rae sremmurd",
            "this could be us|rae sremmurd",
            "mia|kombo the x writer",
            "no le hables de amor|bengochea",
        }
        stmt = (
            select(TrackModel.fingerprint, TrackSkipModel.skipped_at)
            .join(TrackModel, TrackModel.id == TrackSkipModel.track_id)
            .where(TrackSkipModel.user_id == user.id)
            .order_by(TrackSkipModel.skipped_at)
        )
        assert (await async_session_db.execute(stmt)).all() == [
            ("come get her|rae sremmurd", datetime(2017, 1, 10, 12, 32, 36, tzinfo=UTC)),
            ("alone|mxndxz", datetime(2023, 4, 15, 10, 53, 23, tzinfo=UTC)),
        ]

    async def test__skips__played_track__same_track(
        self,
        user: User,
        track_repository: TrackRepository,
        async_session_db: AsyncSession,
        use_case: ImportStreamingHistoryUseCase,
        file_storage: LocalFileStorage,
    ) -> None:
        entry = {
            "master_metadata_track_name": "Played Song",
            "master_metadata_album_artist_name": "Some Artist",
            "spotify_track_uri": "spotify:track:playedsong000000000000",
        }
        await file_storage.put(
            user_id=user.id,
            key="history/played/Streaming_History_Audio_played.json",
            content=json.dumps(
                [
                    {**entry, "ts": "2024-01-01T10:00:00Z", "ms_played": 200_000, "reason_end": "trackdone"},
                    {**entry, "ts": "2024-01-02T10:00:00Z", "ms_played": 5_000, "reason_end": "fwdbtn"},
                ]
            ).encode(),
        )

        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(prefix="history/played", max_entries=1_000),
        )

        assert (report.plays_created, report.skips_created) == (1, 1)
        [user_track] = await track_repository.get_list(user_id=user.id)
        # The skip points to the track the play saved
        skip_track_ids = await async_session_db.scalars(
            select(TrackSkipModel.track_id).where(TrackSkipModel.user_id == user.id)
        )
        assert list(skip_track_ids) == [user_track.track.id]

    async def test__same_fingerprint__different_provider_ids__deduplicates(
        self,
        user: User,
        track_repository: TrackRepository,
        use_case: ImportStreamingHistoryUseCase,
        file_storage: LocalFileStorage,
    ) -> None:
        """Two Spotify IDs for the same song collapse into one DB row with merged play count."""
        await file_storage.put(
            user_id=user.id,
            key="history/dup/Streaming_History_Audio_dup.json",
            content=json.dumps(
                [
                    {
                        "ts": "2024-01-01T10:00:00Z",
                        "ms_played": 200000,
                        "master_metadata_track_name": "Duplicate Song",
                        "master_metadata_album_artist_name": "Duplicate Artist",
                        "master_metadata_album_album_name": "Album A",
                        "spotify_track_uri": "spotify:track:singleversion000000000",
                    },
                    {
                        "ts": "2024-01-02T10:00:00Z",
                        "ms_played": 200000,
                        "master_metadata_track_name": "Duplicate Song",
                        "master_metadata_album_artist_name": "Duplicate Artist",
                        "master_metadata_album_album_name": "Album B",
                        "spotify_track_uri": "spotify:track:albumversion0000000000",
                    },
                ]
            ).encode(),
        )

        report = await use_case.import_history(
            user=user,
            config=ImportStreamingHistoryConfigInput(prefix="history/dup", max_entries=1_000, min_ms_played=0),
        )

        assert report.unique_track_ids == 1
        assert report.tracks_created == 1
        assert report.plays_total == 2

        [user_track] = await track_repository.get_list(user_id=user.id)
        assert user_track.track.fingerprint == "duplicate song|duplicate artist"
        assert user_track.played_count == 2
        assert user_track.played_at_first == datetime(2024, 1, 1, 10, 0, 0, tzinfo=UTC)
        assert user_track.played_at_last == datetime(2024, 1, 2, 10, 0, 0, tzinfo=UTC)
