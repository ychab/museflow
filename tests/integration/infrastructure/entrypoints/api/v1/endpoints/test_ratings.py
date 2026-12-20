import uuid

from fastapi import status
from httpx import AsyncClient

from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.domain.entities.user import User
from museflow.domain.enums import TrackSource
from museflow.infrastructure.entrypoints.api.main import app

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TestTrackUnratedList:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("track_unrated_list")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"source": "history"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__history(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        less_played_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.HISTORY, score=None, played_count=1
        )
        track_db = await TrackModelFactory.create_async()
        most_played_db = await UserTrackModelFactory.create_async(
            user_id=user.id, track_id=track_db.id, source=TrackSource.HISTORY, score=None, played_count=3
        )
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY, score=7, played_count=5)
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.HISTORY, score=None, rating_skipped=True, played_count=5
        )
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY, score=None)

        response = await async_client.get(url, params={"source": "history"})

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        # Unrated and not skipped for good, the most played first
        assert [item["id"] for item in response_data["items"]] == [str(most_played_db.id), str(less_played_db.id)]
        assert (response_data["total"], response_data["limit"], response_data["offset"]) == (2, 20, 0)
        assert response_data["items"][0] == {
            "id": str(most_played_db.id),
            "name": track_db.name,
            "artists": track_db.artists,
            "album_name": track_db.album_name,
            "played_count": 3,
            "score": None,
            "genres": [],
            "moods": [],
            "locales": None,
            "provider_links": [
                link | {"url": f"https://open.spotify.com/track/{link['provider_id']}"}
                for link in track_db.provider_links
            ],
        }

    async def test__history__artist(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        artist_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.HISTORY, score=None, artists=["Nina Vale"]
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.HISTORY, score=None, artists=["Otto Brune"]
        )

        response = await async_client.get(url, params={"source": "history", "artist": "nina vale"})

        assert response.status_code == status.HTTP_200_OK
        assert [item["id"] for item in response.json()["items"]] == [str(artist_db.id)]

    async def test__discovery(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        older_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY, score=None)
        newer_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY, score=None)
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY, score=4)
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY, score=None)

        response = await async_client.get(url, params={"source": "discovery"})

        assert response.status_code == status.HTTP_200_OK
        # Unrated, the newest first
        assert [item["id"] for item in response.json()["items"]] == [str(newer_db.id), str(older_db.id)]

    async def test__discovery__artist__refused(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"source": "discovery", "artist": "Nina Vale"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"] == "The artist filter applies to the history tracks only"
        assert response.json()["code"] == "artist_filter_not_applicable"

    async def test__page(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        await UserTrackModelFactory.create_batch_async(
            size=3, user_id=user.id, source=TrackSource.DISCOVERY, score=None
        )

        response = await async_client.get(url, params={"source": "discovery", "limit": 2, "offset": 2})

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        assert len(response_data["items"]) == 1
        assert (response_data["total"], response_data["limit"], response_data["offset"]) == (3, 2, 2)

    @pytest.mark.parametrize("source", ["all", "playlist"])
    async def test__source__invalid(
        self,
        url: str,
        source: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.get(url, params={"source": source})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    async def test__artist__unstorable(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"source": "history", "artist": "Nina\x00Vale"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["errors"][0]["loc"] == ["query", "artist"]

    async def test__other_user(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id, source=TrackSource.DISCOVERY, score=None)

        response = await async_client.get(url, params={"source": "discovery"})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


class TestTrackRatingsReset:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("track_ratings_reset")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.delete(url, params={"source": "history"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        history_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY, score=7)
        rating_skipped_db = await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.HISTORY, score=None, rating_skipped=True
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, source=TrackSource.HISTORY, score=None, rating_skipped=False
        )
        discovery_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY, score=4)
        other_user_db = await UserModelFactory.create_async()
        other_db = await UserTrackModelFactory.create_async(
            user_id=other_user_db.id, source=TrackSource.HISTORY, score=6
        )

        response = await async_client.delete(url, params={"source": "history"})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"reset_count": 2}
        for user_track_db in (history_db, rating_skipped_db, discovery_db, other_db):
            await async_session_db.refresh(user_track_db)
        assert history_db.score is None
        assert rating_skipped_db.rating_skipped is False
        assert (discovery_db.score, other_db.score) == (4, 6)

    async def test__source__all(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        history_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY, score=7)
        discovery_db = await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.DISCOVERY, score=4)

        response = await async_client.delete(url, params={"source": "all"})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"reset_count": 2}
        for user_track_db in (history_db, discovery_db):
            await async_session_db.refresh(user_track_db)
        assert (history_db.score, discovery_db.score) == (None, None)

    async def test__source__missing(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.delete(url)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class TestTrackRate:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.put(
            app.url_path_for("track_rate", track_id=str(uuid.uuid4())), json={"score": 5}
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("score", [None, 3])
    async def test__nominal(
        self,
        score: int | None,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        # Unrated, or rated again: the latest score wins
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id, score=score)

        response = await async_client.put(
            app.url_path_for("track_rate", track_id=str(user_track_db.id)), json={"score": 8}
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT
        await async_session_db.refresh(user_track_db)
        assert user_track_db.score == 8

    @pytest.mark.parametrize("score", [-1, 11])
    async def test__score__out_of_bounds(
        self,
        score: int,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id, score=None)

        response = await async_client.put(
            app.url_path_for("track_rate", track_id=str(user_track_db.id)), json={"score": score}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        await async_session_db.refresh(user_track_db)
        assert user_track_db.score is None

    async def test__other_user__not_found(
        self,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        user_track_db = await UserTrackModelFactory.create_async(user_id=other_user_db.id, score=None)

        response = await async_client.put(
            app.url_path_for("track_rate", track_id=str(user_track_db.id)), json={"score": 8}
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"] == "Track not found"
        await async_session_db.refresh(user_track_db)
        assert user_track_db.score is None

    async def test__catalog_id__not_found(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id)

        response = await async_client.put(
            app.url_path_for("track_rate", track_id=str(user_track_db.track_id)), json={"score": 8}
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND


class TestTrackRatingSkip:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.put(app.url_path_for("track_rating_skip", track_id=str(uuid.uuid4())))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        user_track_db = await UserTrackModelFactory.create_async(user_id=user.id, rating_skipped=False)

        response = await async_client.put(app.url_path_for("track_rating_skip", track_id=str(user_track_db.id)))

        assert response.status_code == status.HTTP_204_NO_CONTENT
        await async_session_db.refresh(user_track_db)
        assert user_track_db.rating_skipped is True

    async def test__other_user__not_found(
        self,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        user_track_db = await UserTrackModelFactory.create_async(user_id=other_user_db.id, rating_skipped=False)

        response = await async_client.put(app.url_path_for("track_rating_skip", track_id=str(user_track_db.id)))

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"] == "Track not found"
        await async_session_db.refresh(user_track_db)
        assert user_track_db.rating_skipped is False
