from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import Final
from typing import cast

from sqlalchemy import select
from sqlalchemy import true
from sqlalchemy.ext.asyncio import AsyncSession

from polyfactory import Use

from museflow.domain.const import TRACK_SCORE_MAX
from museflow.domain.const import TRACK_SCORE_MIN
from museflow.domain.entities.track import UserTrack as UserTrackEntity
from museflow.domain.enums import MusicProvider
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.database.models import TrackPlayModel
from museflow.infrastructure.adapters.database.models import TrackSkipModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.database.repositories.track_play import TrackPlaySQLRepository

from tests.integration.factories.models.base import BaseModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TrackPlayModelFactory(BaseModelFactory[TrackPlayModel]):
    __model__ = TrackPlayModel


class TrackSkipModelFactory(BaseModelFactory[TrackSkipModel]):
    __model__ = TrackSkipModel


class TrackModelFactory(BaseModelFactory[TrackModel]):
    __model__ = TrackModel

    name = Use(BaseModelFactory.__faker__.name)
    # Never empty: the Track entity recomputes an empty fingerprint in __post_init__, breaking lookups by fingerprint.
    fingerprint = Use(BaseModelFactory.__faker__.sha256)
    # Free, as every track the import creates: a claim drawn at random would hide the track from the enrichment
    enrich_retry_at = None

    genres = Use(lambda: cast(list[str], []))
    moods = Use(lambda: cast(list[str], []))
    locales = None

    provider_links = Use(
        lambda: [{"provider": MusicProvider.SPOTIFY.value, "provider_id": str(BaseModelFactory.__faker__.uuid4())}]
    )

    artists = Use(lambda: [BaseModelFactory.__faker__.name()])
    album_name = Use(
        lambda: BaseModelFactory.__faker__.sentence(nb_words=3) if BaseModelFactory.__faker__.boolean() else None
    )


class UserTrackModelFactory(BaseModelFactory[UserTrackModel]):
    __model__ = UserTrackModel

    _TRACK_FIELDS: Final[frozenset[str]] = frozenset(
        {"name", "fingerprint", "artists", "album_name", "provider_links", "genres", "moods", "locales"}
    )

    # The column knows no range, the entity does: a draw outside it fails on read
    score = Use(
        lambda: (
            BaseModelFactory.__faker__.random_int(TRACK_SCORE_MIN, TRACK_SCORE_MAX)
            if BaseModelFactory.__faker__.boolean()
            else None
        )
    )
    rating_skipped = False

    @classmethod
    async def create_async(
        cls,
        *,
        played_count: int | None = None,
        played_at_first: datetime | None = None,
        played_at_last: datetime | None = None,
        **kwargs: Any,
    ) -> UserTrackModel:
        """Creates the user's track, then the plays that give it the play data asked for, its `played_count` kept.

        Its track is created too, with the fields given (`name`, `genres`), unless `track_id` names the one to share.
        One play falls on each date given, the others a second apart after the first date (before the last one when
        only the last is given). No play data asked for means no play.
        """
        if "user_id" not in kwargs:
            user = await UserModelFactory.create_async()
            kwargs["user_id"] = user.id

        track_fields = {field: kwargs.pop(field) for field in cls._TRACK_FIELDS & kwargs.keys()}
        if "track_id" in kwargs and track_fields:
            raise ValueError(f"The shared track has its own {', '.join(sorted(track_fields))}: set them on it")

        if "track_id" not in kwargs:
            track_db = await TrackModelFactory.create_async(**track_fields)
            kwargs["track_id"] = track_db.id

        played_at = sorted({moment for moment in (played_at_first, played_at_last) if moment is not None})
        anchor, step = (played_at_last, -1) if played_at_first is None and played_at_last else (played_at_first, 1)
        anchor = anchor or datetime(2024, 1, 1, tzinfo=UTC)
        offset = 1

        while played_count is not None and len(played_at) < played_count:
            played_at.append(anchor + timedelta(seconds=step * offset))
            offset += 1

        # The column the history import keeps with the plays: a draw would not match them
        user_track_db = await super().create_async(played_count=len(played_at), **kwargs)

        for moment in played_at:
            await TrackPlayModelFactory.create_async(user_track_id=user_track_db.id, played_at=moment)

        return user_track_db

    @classmethod
    async def create_entity_async(cls, **kwargs: Any) -> UserTrackEntity:
        """Creates the user's track and its plays, as `create_async`, and returns it as the repositories load it."""
        user_track_db = await cls.create_async(**kwargs)
        session = cast(AsyncSession, cls.__async_session__)
        plays = TrackPlaySQLRepository.plays_summary(UserTrackModel)
        track_db, played_count, first, last = (
            await session.execute(
                select(TrackModel, plays.c.played_count, plays.c.played_at_first, plays.c.played_at_last)
                .select_from(UserTrackModel)
                .join(TrackModel, TrackModel.id == UserTrackModel.track_id)
                .join(plays, true())
                .where(UserTrackModel.id == user_track_db.id)
            )
        ).one()
        return user_track_db.to_entity(track_db, played_count=played_count, played_at_first=first, played_at_last=last)

    @classmethod
    async def create_batch_async(cls, size: int, **kwargs: Any) -> list[UserTrackModel]:
        if "user_id" not in kwargs:
            user = await UserModelFactory.create_async()
            kwargs["user_id"] = user.id

        return [await cls.create_async(**kwargs) for _ in range(size)]
