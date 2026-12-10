from museflow.infrastructure.adapters.database.models import TrackPlayModel

from tests.integration.factories.models.track import UserTrackModelFactory
from tests.unit.factories.value_objects.track import TrackPlayFactory


class TestTrackModel:
    async def test__artists__list_of_strings(self) -> None:
        track = await UserTrackModelFactory.create_async(artists=["Grupo Niche", "Featured Artist"])
        assert track.artists == ["Grupo Niche", "Featured Artist"]

    async def test__album_name__string(self) -> None:
        track = await UserTrackModelFactory.create_async(album_name="Llegó la Salsa")
        assert track.album_name == "Llegó la Salsa"

    async def test__album_name__none(self) -> None:
        track = await UserTrackModelFactory.create_async(album_name=None)
        assert track.album_name is None


class TestTrackPlayModel:
    def test__from_entity__to_entity__round_trip(self) -> None:
        play = TrackPlayFactory.build()

        assert TrackPlayModel.from_entity(play).to_entity() == play
