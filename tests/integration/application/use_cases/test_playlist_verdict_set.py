import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.playlist_verdict_set import set_playlist_verdict
from museflow.domain.entities.user import User
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.domain.enums import VerdictReason
from museflow.infrastructure.adapters.database.models.playlist import PlaylistVerdictModel

from tests.integration.factories.models.llm import LLMUsageModelFactory
from tests.integration.factories.models.playlist import PlaylistModelFactory


class TestSetPlaylistVerdictUseCase:
    async def test__nominal(self, async_session_db: AsyncSession, uow: UnitOfWorkPort, user: User) -> None:
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id, type=PlaylistType.DISCOVERY, focus=DiscoveryFocus.ROOTS_REVIVAL
        )
        run_id = uuid.uuid4()
        for step in ("advisor_artists", "advisor_picks"):
            await LLMUsageModelFactory.create_async(
                user_id=user.id, playlist_id=playlist_db.id, run_id=run_id, step=step
            )

        await set_playlist_verdict(
            user=user,
            playlist_id=playlist_db.id,
            verdict=Verdict.DOWN,
            reason=VerdictReason.ALREADY_KNOWN,
            uow=uow,
        )

        verdict_db = (await async_session_db.execute(select(PlaylistVerdictModel))).scalar_one()
        assert (verdict_db.user_id, verdict_db.playlist_id) == (user.id, playlist_db.id)
        assert (verdict_db.verdict, verdict_db.reason) == (Verdict.DOWN, VerdictReason.ALREADY_KNOWN)
        # What tells how the playlist was made, once it is deleted
        assert (verdict_db.type, verdict_db.focus) == (PlaylistType.DISCOVERY, DiscoveryFocus.ROOTS_REVIVAL)
        assert verdict_db.run_id == run_id

    async def test__no_usage(self, async_session_db: AsyncSession, uow: UnitOfWorkPort, user: User) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)
        await LLMUsageModelFactory.create_async(user_id=user.id)  # another run, linked to no playlist

        await set_playlist_verdict(user=user, playlist_id=playlist_db.id, verdict=Verdict.UP, reason=None, uow=uow)

        verdict_db = (await async_session_db.execute(select(PlaylistVerdictModel))).scalar_one()
        assert verdict_db.run_id is None
