from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.inputs.rate import RatingEntryInput
from museflow.application.inputs.track import ProviderLinkEntryInput
from museflow.application.mappers.track import to_track_entry_input
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_ratings_import import import_ratings
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import UserTrackModel

from tests.integration.factories.models.track import UserTrackModelFactory


class TestImportRatingsUseCase:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort, async_session_db: AsyncSession) -> None:
        rated = await UserTrackModelFactory.create_entity_async(
            user_id=user.id, source=TrackSource.HISTORY, score=None, rating_skipped=False
        )
        rating_skipped = await UserTrackModelFactory.create_entity_async(
            user_id=user.id, score=None, rating_skipped=False
        )
        entries = [
            RatingEntryInput(**to_track_entry_input(rated).model_dump()).model_copy(
                update={"score": 9, "source": TrackSource.DISCOVERY}
            ),
            RatingEntryInput(**to_track_entry_input(rating_skipped).model_dump()).model_copy(
                update={"rating_skipped": True}
            ),
        ]

        result = await import_ratings(user_id=user.id, entries=entries, uow=uow)

        assert (result.imported_count, result.rating_skipped_count, result.created_count) == (1, 1, 0)

        stmt = (
            select(UserTrackModel).where(UserTrackModel.user_id == user.id).execution_options(populate_existing=True)
        )
        tracks_db = {track.id: track for track in (await async_session_db.execute(stmt)).scalars()}
        assert tracks_db.keys() == {rated.id, rating_skipped.id}
        assert tracks_db[rated.id].score == 9
        # Discovered, then played: the history alone gives back one source of the two.
        assert tracks_db[rated.id].source == TrackSource.HISTORY | TrackSource.DISCOVERY
        assert tracks_db[rating_skipped.id].rating_skipped is True

    async def test__rated_and_rating_skipped__both_kept(
        self,
        user: User,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        user_track = await UserTrackModelFactory.create_entity_async(user_id=user.id, score=None, rating_skipped=False)
        entry = RatingEntryInput(**to_track_entry_input(user_track).model_dump())
        entries = [entry.model_copy(update={"score": 4}), entry.model_copy(update={"rating_skipped": True})]

        result = await import_ratings(user_id=user.id, entries=entries, uow=uow)

        assert (result.imported_count, result.rating_skipped_count, result.created_count) == (1, 1, 0)

        stmt = select(UserTrackModel.score, UserTrackModel.rating_skipped).where(UserTrackModel.user_id == user.id)
        assert (await async_session_db.execute(stmt)).one() == (4, True)

    async def test__missing_track__recreated(
        self,
        user: User,
        uow: UnitOfWorkPort,
        async_session_db: AsyncSession,
    ) -> None:
        entries = [
            RatingEntryInput(
                fingerprint="discovery-fp",
                score=8,
                name="Fictional Song",
                artists=["Fictional Artist"],
                album_name="Fictional Album",
                source=TrackSource.DISCOVERY,
                # Two releases of one song, merged into one track
                provider_links=[
                    ProviderLinkEntryInput(provider=MusicProvider.SPOTIFY, provider_id="single-id"),
                    ProviderLinkEntryInput(provider=MusicProvider.SPOTIFY, provider_id="album-id"),
                ],
            ),
            RatingEntryInput(
                fingerprint="rating-skipped-fp",
                rating_skipped=True,
                name="Other Song",
                artists=["Other Artist"],
                source=TrackSource.HISTORY,
                provider_links=[ProviderLinkEntryInput(provider=MusicProvider.SPOTIFY, provider_id="other-id")],
            ),
        ]

        result = await import_ratings(user_id=user.id, entries=entries, uow=uow)

        assert result.imported_count == 1
        assert result.rating_skipped_count == 1
        assert result.created_count == 2

        stmt = (
            select(TrackModel, UserTrackModel)
            .join(UserTrackModel, UserTrackModel.track_id == TrackModel.id)
            .where(UserTrackModel.user_id == user.id)
        )
        rows = {row.TrackModel.fingerprint: row for row in await async_session_db.execute(stmt)}
        discovery_db, discovery_user_db = rows["discovery-fp"]
        assert discovery_db.name == "Fictional Song"
        assert discovery_db.artists == ["Fictional Artist"]
        assert discovery_db.album_name == "Fictional Album"
        assert discovery_db.provider_links == [
            {"provider": "spotify", "provider_id": "single-id"},
            {"provider": "spotify", "provider_id": "album-id"},
        ]
        assert (discovery_user_db.score, discovery_user_db.source) == (8, TrackSource.DISCOVERY)
        assert rows["rating-skipped-fp"].UserTrackModel.rating_skipped is True
