from dataclasses import replace
from typing import Any

from sqlalchemy import delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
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

        stmt = select(UserTrackModel.score).where(UserTrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).scalar_one() == 9

    async def test__reimport_overrides(
        self,
        user: User,
        async_session_db: AsyncSession,
        entry: dict[str, Any],
    ) -> None:
        await rate_import_logic(email=user.email, data=[{**entry, "score": 9}])
        await rate_import_logic(email=user.email, data=[{**entry, "score": 5}])

        stmt = select(UserTrackModel.score).where(UserTrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).scalar_one() == 5

    async def test__score_skipped_entry__persists_flag(
        self,
        user: User,
        async_session_db: AsyncSession,
        entry: dict[str, Any],
    ) -> None:
        result = await rate_import_logic(email=user.email, data=[{**entry, "score_skipped": True}])

        assert (result.imported_count, result.skipped_count) == (0, 1)

        stmt = select(UserTrackModel.score_skipped).where(UserTrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).scalar_one() is True

    async def test__reset__discovery_track_kept(
        self,
        user: User,
        async_session_db: AsyncSession,
        uow: UnitOfWorkPort,
    ) -> None:
        # A discovery rated but never played: the streaming history import does not bring it back after a reset
        lost = await UserTrackModelFactory.create_entity_async(user_id=user.id, source=TrackSource.DISCOVERY, score=8)
        data = await rate_export_logic(email=user.email)
        await async_session_db.execute(delete(UserTrackModel))
        await async_session_db.execute(delete(TrackModel))

        result = await rate_import_logic(email=user.email, data=data)
        # The enrichment import then finds the recreated track
        enrichment = await enrich_import_logic(
            email=user.email,
            data=[{"fingerprint": lost.track.fingerprint, "genres": ["folk"]}],
        )

        assert result.created_count == 1
        assert result.imported_count == 1
        assert enrichment.imported_count == 1

        async with uow:
            [restored] = await uow.tracks.get_list(user_id=user.id)
        assert restored.id != lost.id
        assert restored.track.id != lost.track.id
        assert (restored.source, restored.score) == (TrackSource.DISCOVERY, 8)
        assert restored.track == replace(lost.track, id=restored.track.id, genres=[GenreTag.FOLK], locales=None)
