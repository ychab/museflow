from unittest.mock import ANY

from fastapi import status
from httpx import AsyncClient

import pytest

from museflow.domain.entities.user import User
from museflow.domain.enums import TrackSource
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.api.main import app

from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TestStatsTopArtists:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("stats_top_artists_get")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal__other_user_left_out(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Nina Vale"], score=8, played_count=3)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Nina Vale"], score=6, played_count=1)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Otto Brune"], score=None, played_count=2)
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id, artists=["Nina Vale"], score=2)

        response = await async_client.get(url, params={"sort": "track_count"})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "items": [
                {
                    "artist": "Nina Vale",
                    "track_count": 2,
                    "plays_count": 4,
                    "rated_count": 2,
                    "rate_avg": 7.0,
                    "quality_score": 7.0,
                    "overall_score": ANY,
                },
                {
                    "artist": "Otto Brune",
                    "track_count": 1,
                    "plays_count": 2,
                    "rated_count": 0,
                    "rate_avg": None,
                    "quality_score": None,
                    "overall_score": ANY,
                },
            ],
        }

    async def test__filters(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        await UserTrackModelFactory.create_async(
            user_id=user.id, artists=["Nina Vale"], score=8, source=TrackSource.HISTORY
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, artists=["Otto Brune"], score=3, source=TrackSource.HISTORY
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, artists=["Lia Moss"], score=9, source=TrackSource.DISCOVERY
        )

        response = await async_client.get(url, params={"source": "history", "score_min": 5, "sort": "rate_avg"})

        assert response.status_code == status.HTTP_200_OK
        assert [(item["artist"], item["rated_count"]) for item in response.json()["items"]] == [
            ("Nina Vale", 1),
            ("Otto Brune", 0),
        ]

    # Two artists rated 10 and 0, on one track each: the library's average is 5
    @pytest.mark.parametrize(
        ("params", "quality_score"),
        [({}, (5 * 5 + 10) / 6), ({"confidence": 0}, 10.0)],
        ids=["setting", "given"],
    )
    async def test__confidence(
        self,
        url: str,
        params: dict[str, int],
        quality_score: float,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "STATS_BAYESIAN_CONFIDENCE", 5)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Nina Vale"], score=10)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Otto Brune"], score=0)

        response = await async_client.get(url, params={"sort": "quality", **params})

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["items"][0]["quality_score"] == pytest.approx(quality_score)

    @pytest.mark.parametrize(
        "params",
        [{"score_min": 11}, {"confidence": 101}, {"limit": 201}],
        ids=["score_out_of_range", "confidence_too_high", "limit_too_high"],
    )
    async def test__params__invalid(
        self,
        url: str,
        params: dict[str, int],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.get(url, params=params)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    async def test__score_min_above_max(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"score_min": 8, "score_max": 2})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"] == "The lowest rating cannot be above the highest"
        assert response.json()["code"] == "rating_range_invalid"


class TestStatsTopTags:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("stats_top_tags_get")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal__other_user_left_out(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=["rock", "post-rock"], score=8, played_count=1
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, genres=["rock", "indie-rock"], score=6, played_count=2
        )
        await UserTrackModelFactory.create_async(user_id=user.id, genres=[], score=10)
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id, genres=["jazz", "bebop"], score=4)

        response = await async_client.get(url, params={"field": "genre", "tier": "macro"})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "items": [
                {
                    "tag": "rock",
                    "track_count": 2,
                    "plays_count": 3,
                    "rated_count": 2,
                    "rate_avg": 7.0,
                    "quality_score": ANY,
                    "overall_score": ANY,
                },
            ],
            "unenriched_count": 1,
        }

    async def test__tier__other_field(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"field": "mood", "tier": "macro"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"] == "A tier applies to the genres only"
        assert response.json()["code"] == "tier_not_applicable"


class TestStatsTopTracks:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("stats_top_tracks_get")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal__other_user_left_out(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        otto_db = await UserTrackModelFactory.create_async(
            user_id=user.id, artists=["Otto Brune"], score=8, played_count=1
        )
        track_db = await TrackModelFactory.create_async(artists=["Nina Vale"])
        nina_db = await UserTrackModelFactory.create_async(
            user_id=user.id, track_id=track_db.id, score=8, played_count=2
        )
        await UserTrackModelFactory.create_async(user_id=user.id, score=None)
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id, score=10)

        response = await async_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        # At equal rating, by primary artist
        assert [item["id"] for item in data["items"]] == [str(nina_db.id), str(otto_db.id)]
        assert data["items"][0] == {
            "id": str(nina_db.id),
            "name": track_db.name,
            "artists": ["Nina Vale"],
            "album_name": track_db.album_name,
            "played_count": 2,
            "score": 8,
            "genres": [],
            "moods": [],
            "locales": None,
            "provider_links": [
                link | {"url": f"https://open.spotify.com/track/{link['provider_id']}"}
                for link in track_db.provider_links
            ],
        }

    async def test__sort_and_limit(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, score=10, played_count=1)
        most_played_db = await UserTrackModelFactory.create_async(user_id=user.id, score=6, played_count=9)

        response = await async_client.get(url, params={"sort": "played_count", "limit": 1})

        assert response.status_code == status.HTTP_200_OK
        assert [item["id"] for item in response.json()["items"]] == [str(most_played_db.id)]


class TestStatsArtistCandidates:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("stats_artist_candidates_get")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal__other_user_left_out(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Nina Vale"], score=9)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Nina Vale"], score=None)
        await UserTrackModelFactory.create_batch_async(size=3, user_id=user.id, artists=["Otto Brune"], score=10)
        await UserTrackModelFactory.create_async(user_id=user.id, artists=["Lia Moss"], score=4)
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id, artists=["Eva Rook"], score=10)

        response = await async_client.get(url, params={"max_tracks": 2, "min_avg": 7})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "items": [{"artist": "Nina Vale", "avg_score": 9.0, "rated_count": 1, "total_count": 2}],
        }

    @pytest.mark.parametrize(
        "params",
        [{"max_tracks": 0}, {"min_avg": 11}, {"limit": 0}],
        ids=["max_tracks_zero", "min_avg_out_of_range", "limit_zero"],
    )
    async def test__params__invalid(
        self,
        url: str,
        params: dict[str, int],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.get(url, params=params)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
