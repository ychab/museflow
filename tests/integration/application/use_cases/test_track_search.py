from museflow.application.outputs.pagination import TrackPageKey
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.track_search import search_tracks
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider

from tests.integration.factories.models.track import UserTrackModelFactory


class TestGetTracks:
    async def test__pages(self, user: User, uow: UnitOfWorkPort) -> None:
        tracks_db = [
            await UserTrackModelFactory.create_async(user_id=user.id, name=name)
            for name in ("Airbag", "Creep", "Lucky")
        ]

        first_page = await search_tracks(
            user_id=user.id,
            provider=MusicProvider.SPOTIFY,
            artist=None,
            name=None,
            source=None,
            after=None,
            limit=2,
            uow=uow,
        )
        last_page = await search_tracks(
            user_id=user.id,
            provider=MusicProvider.SPOTIFY,
            artist=None,
            name=None,
            source=None,
            after=first_page.next_key,
            limit=2,
            uow=uow,
        )

        assert [track.id for track in first_page.items] == [tracks_db[0].id, tracks_db[1].id]
        assert first_page.next_key == TrackPageKey(name="Creep", id=tracks_db[1].id)
        assert [track.id for track in last_page.items] == [tracks_db[2].id]
        assert last_page.next_key is None

    async def test__tracks_added_between_pages__none_shifted(self, user: User, uow: UnitOfWorkPort) -> None:
        tracks_db = [
            await UserTrackModelFactory.create_async(user_id=user.id, name=name)
            for name in ("Airbag", "Creep", "Lucky")
        ]
        first_page = await search_tracks(
            user_id=user.id,
            provider=MusicProvider.SPOTIFY,
            artist=None,
            name=None,
            source=None,
            after=None,
            limit=2,
            uow=uow,
        )
        # One sorted before the page read, one after it: an offset would read Creep again
        await UserTrackModelFactory.create_async(user_id=user.id, name="Abc")
        karma_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Karma Police")

        next_page = await search_tracks(
            user_id=user.id,
            provider=MusicProvider.SPOTIFY,
            artist=None,
            name=None,
            source=None,
            after=first_page.next_key,
            limit=2,
            uow=uow,
        )

        assert [track.id for track in next_page.items] == [karma_db.id, tracks_db[2].id]
        assert next_page.next_key is None
