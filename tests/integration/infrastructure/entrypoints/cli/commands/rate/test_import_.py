from typing import Any

from sqlalchemy import delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.domain.entities.user import User
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.entrypoints.cli.commands.enrich.import_ import enrich_import_logic
from museflow.infrastructure.entrypoints.cli.commands.rate.export import rate_export_logic
from museflow.infrastructure.entrypoints.cli.commands.rate.import_ import rate_import_logic

from tests.integration.factories.models.track import UserTrackModelFactory


class TestRateImportLogic:
    @pytest.fixture
    def entry(self) -> dict[str, Any]:
        return {
            "fingerprint": "fictional song|fictional artist",
            "name": "Fictional Song",
            "artists": ["Fictional Artist"],
            "album_name": None,
            "source": 1,
            "provider_links": [{"provider": "spotify", "provider_id": "track-id"}],
        }

    async def test__nominal(self, user: User, async_session_db: AsyncSession, entry: dict[str, Any]) -> None:
        result = await rate_import_logic(email=user.email, data=[{**entry, "score": 9}])

        assert (result.imported_count, result.created_count) == (1, 1)

        stmt = select(TrackModel.score).where(TrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).scalar_one() == 9

    async def test__reimport_overrides(
        self,
        user: User,
        async_session_db: AsyncSession,
        entry: dict[str, Any],
    ) -> None:
        await rate_import_logic(email=user.email, data=[{**entry, "score": 9}])
        await rate_import_logic(email=user.email, data=[{**entry, "score": 5}])

        stmt = select(TrackModel.score).where(TrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).scalar_one() == 5

    async def test__score_skipped_entry__persists_flag(
        self,
        user: User,
        async_session_db: AsyncSession,
        entry: dict[str, Any],
    ) -> None:
        result = await rate_import_logic(email=user.email, data=[{**entry, "score_skipped": True}])

        assert (result.imported_count, result.skipped_count) == (0, 1)

        stmt = select(TrackModel.score_skipped).where(TrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).scalar_one() is True

    async def test__reset__discovery_track_kept(self, user: User, async_session_db: AsyncSession) -> None:
        # A discovery rated but never played: the streaming history import does not bring it back after a reset
        user_track_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.DISCOVERY, score=8
        )
        data = await rate_export_logic(email=user.email)
        await async_session_db.execute(delete(TrackModel).where(TrackModel.user_id == user.id))

        result = await rate_import_logic(email=user.email, data=data)
        # The enrichment import then finds the recreated track
        enrichment = await enrich_import_logic(
            email=user.email,
            data=[{"fingerprint": user_track_db.fingerprint, "genres": ["folk"]}],
        )

        assert result.created_count == 1
        assert result.imported_count == 1
        assert enrichment.imported_count == 1

        stmt = select(TrackModel).where(TrackModel.user_id == user.id)
        restored = (await async_session_db.execute(stmt)).scalar_one()
        assert restored.id != user_track_db.id
        assert restored.fingerprint == user_track_db.fingerprint
        assert restored.name == user_track_db.name
        assert restored.artists == user_track_db.artists
        assert restored.album_name == user_track_db.album_name
        assert restored.provider_links == user_track_db.provider_links
        assert restored.source == TrackSource.DISCOVERY
        assert restored.score == 8
        assert restored.genres == ["folk"]
