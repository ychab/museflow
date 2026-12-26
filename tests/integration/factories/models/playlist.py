import uuid
from typing import Any

from polyfactory import Use
from polyfactory.decorators import post_generated

from museflow.domain.const import GENRE_MACRO_TAGS
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistTrackModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistVerdictModel

from tests.integration.factories.models.base import BaseModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


class PlaylistModelFactory(BaseModelFactory[PlaylistModel]):
    __model__ = PlaylistModel

    # A playlist made by hand, as the CLI does: a random job would break the foreign key
    job_id = None
    # Never empty: the import refuses an empty title (`PlaylistTitle`)
    title = Use(BaseModelFactory.__faker__.sentence, nb_words=3)
    # A macro genre, the only kind a playlist stores: the column, a bare String, gives polyfactory no choice of values
    dominant_genre = Use(BaseModelFactory.__faker__.random_element, [genre.value for genre in GENRE_MACRO_TAGS])
    # A Spotify ID (base62, 22 characters): String(512) gives polyfactory no min length nor alphabet, and a random
    # value (empty, or with symbols) misses the WireMock stubs, which match `spotify:playlist:[A-Za-z0-9]+`
    provider_id = Use(BaseModelFactory.__faker__.pystr, min_chars=22, max_chars=22)

    @post_generated
    @classmethod
    def profile_id(cls) -> uuid.UUID | None:
        # create_async injects the real FK value explicitly via kwargs when type == DISCOVERY.
        return None

    @post_generated
    @classmethod
    def reasoning(cls, type: PlaylistType) -> str | None:
        return cls.__faker__.paragraph() if type == PlaylistType.DISCOVERY else None

    @post_generated
    @classmethod
    def prompt(cls, type: PlaylistType) -> str | None:
        return cls.__faker__.sentence() if type == PlaylistType.DISCOVERY else None

    @classmethod
    async def create_async(cls, **kwargs: Any) -> PlaylistModel:
        user_track_ids: list[uuid.UUID] | None = kwargs.pop("user_track_ids", None)
        playlist_type: PlaylistType = kwargs.get("type", PlaylistType.DISCOVERY)

        if "user_id" not in kwargs:
            user = await UserModelFactory.create_async()
            kwargs["user_id"] = user.id

        if playlist_type == PlaylistType.DISCOVERY and "profile_id" not in kwargs:
            taste_profile = await TasteProfileModelFactory.create_async(user_id=kwargs["user_id"])
            kwargs["profile_id"] = taste_profile.id

        if user_track_ids is None:
            tracks = await UserTrackModelFactory.create_batch_async(3, user_id=kwargs["user_id"])
            user_track_ids = [track.id for track in tracks]

        playlist = await super().create_async(**kwargs)

        if user_track_ids:
            session = cls.__async_session__

            for i, user_track_id in enumerate(user_track_ids):
                session.add(PlaylistTrackModel(playlist_id=playlist.id, user_track_id=user_track_id, position=i))  # type: ignore[union-attr]

            await session.flush()  # type: ignore[union-attr]

        return playlist


class PlaylistVerdictModelFactory(BaseModelFactory[PlaylistVerdictModel]):
    __model__ = PlaylistVerdictModel

    # A rule of the use case: a history playlist takes no verdict
    type = PlaylistType.DISCOVERY
    # An entity rule: only a verdict down takes a reason
    reason = None
    # Set when the playlist is deleted
    tracks_count = None
    rated_count = None
    rated_sum = None

    @classmethod
    async def create_async(cls, **kwargs: Any) -> PlaylistVerdictModel:
        if "playlist_id" not in kwargs:
            playlist_db = await PlaylistModelFactory.create_async(type=PlaylistType.DISCOVERY)
            kwargs |= {"user_id": playlist_db.user_id, "playlist_id": playlist_db.id}
        return await super().create_async(**kwargs)
