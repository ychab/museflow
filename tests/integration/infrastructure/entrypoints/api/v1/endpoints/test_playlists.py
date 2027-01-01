import uuid
from datetime import UTC
from datetime import datetime
from decimal import Decimal
from email.utils import format_datetime

from fastapi import status
from httpx import AsyncClient

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.domain.entities.auth import OAuthProviderUserToken
from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobStatus
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import MoodTag
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.enums import TrackSource
from museflow.domain.utils.llm import get_period_bounds
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistVerdictModel
from museflow.infrastructure.entrypoints.api.const import PAGE_LIMIT_MAX
from museflow.infrastructure.entrypoints.api.main import app
from museflow.infrastructure.settings.app import app_settings

from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.playlist import PlaylistVerdictModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.integration.utils.wiremock import WireMockContext


class TestPlaylistList:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("playlist_list"))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.headers["content-type"] == "application/problem+json"
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json()["detail"] == "Not authenticated"
        assert response.json()["code"] == "not_authenticated"

    async def test__nominal(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        first = await UserTrackModelFactory.create_entity_async(user_id=user.id)
        second = await UserTrackModelFactory.create_entity_async(user_id=user.id)
        playlists_db = [
            await PlaylistModelFactory.create_async(
                user_id=user.id, provider=MusicProvider.SPOTIFY, user_track_ids=[first.id, second.id]
            )
            for _ in range(3)
        ]

        response = await async_client.get(app.url_path_for("playlist_list"), params={"limit": 2, "offset": 1})

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        # The newest first: the page skips the newest one, the total counts every page
        assert [item["id"] for item in response_data["items"]] == [str(playlists_db[1].id), str(playlists_db[0].id)]
        assert response_data["total"] == 3
        assert (response_data["limit"], response_data["offset"]) == (2, 1)
        assert response_data["items"][0] == {
            "id": str(playlists_db[1].id),
            "title": playlists_db[1].title,
            "type": playlists_db[1].type.value,
            "provider": playlists_db[1].provider.value,
            "provider_id": playlists_db[1].provider_id,
            "url": f"https://open.spotify.com/playlist/{playlists_db[1].provider_id}",
            "cover_provider_id": first.track.provider_links[0].provider_id,
            "dominant_genre": playlists_db[1].dominant_genre,
            "prompt": playlists_db[1].prompt,
            "focus": playlists_db[1].focus.value if playlists_db[1].focus else None,
            "verdict": None,
            "verdict_reason": None,
            "created_at": playlists_db[1].created_at.isoformat().replace("+00:00", "Z"),
        }

    async def test__default_page(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("playlist_list"))

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}

    async def test__type(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        explore_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.EXPLORE)
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)

        response = await async_client.get(app.url_path_for("playlist_list"), params={"type": PlaylistType.EXPLORE})

        assert response.status_code == status.HTTP_200_OK
        assert [item["id"] for item in response.json()["items"]] == [str(explore_db.id)]

    async def test__other_user(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        other_user_db = await UserModelFactory.create_async()
        await PlaylistModelFactory.create_async(user_id=other_user_db.id)

        response = await async_client.get(app.url_path_for("playlist_list"))

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["total"] == 0

    @pytest.mark.parametrize(
        ("params", "field"),
        [
            ({"limit": 0}, "limit"),
            ({"limit": PAGE_LIMIT_MAX + 1}, "limit"),
            ({"offset": -1}, "offset"),
        ],
    )
    async def test__page__out_of_bounds(
        self,
        params: dict[str, int],
        field: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        url = app.url_path_for("playlist_list")

        response = await async_client.get(url, params=params)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.headers["content-type"] == "application/problem+json"
        response_data = response.json()
        assert response_data["detail"] == "The request is invalid"
        assert response_data["instance"] == url
        assert response_data["errors"][0]["loc"] == ["query", field]


class TestPlaylistDiscoveryCreate:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("playlist_discovery_create")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        url: str,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="winter", is_default=True)

        response = await async_client.post(url, json={"prompt": "lo-fi jazz for focus", "playlist_limit": 5})

        assert response.status_code == status.HTTP_202_ACCEPTED
        response_data = response.json()
        assert response.headers["Location"] == app.url_path_for("job_get", job_id=response_data["id"])
        assert response.headers["Retry-After"] == str(app_settings.JOB_POLL_INTERVAL_SECONDS)
        assert (response_data["kind"], response_data["status"]) == ("playlist_discovery_create", JobStatus.PENDING)
        assert response_data["input"] == {
            "provider": "spotify",
            "prompt": "lo-fi jazz for focus",
            "focus": None,
            "profile_name": "winter",
            "title": None,
            "playlist_limit": 5,
        }
        assert response_data["result"] is None

    @pytest.mark.parametrize(
        "body",
        [{"playlist_limit": 31}, {"prompt": "x" * 501}, {"profile_name": "my profile"}],
        ids=["limit", "prompt", "profile_name"],
    )
    async def test__body__invalid(
        self,
        url: str,
        access_token: str,
        async_client: AsyncClient,
        body: dict[str, object],
    ) -> None:
        response = await async_client.post(url, json=body)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    async def test__provider_not_connected(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, is_default=True)

        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "The provider is not connected: connect it first"

    async def test__profile__not_found(
        self,
        url: str,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"profile_name": "winter"})

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"] == "Taste profile not found"

    async def test__profile__building(
        self,
        url: str,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await TasteProfileModelFactory.create_async(
            user_id=user.id, is_default=True, status=TasteProfileStatus.BUILDING
        )

        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "This taste profile is still building: wait for its build to finish"

    async def test__llm_budget_exceeded(
        self, url: str, user: User, access_token: str, async_client: AsyncClient
    ) -> None:
        # A budget of 0 forbids any paid job.
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal(0))
        _, week_end = get_period_bounds(LLMBudgetPeriod.WEEK, datetime.now(UTC))

        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert response.headers["Retry-After"] == format_datetime(week_end, usegmt=True)
        assert (
            response.json()["detail"]
            == "The LLM quota of the period is used up: try again after the date in Retry-After"
        )


class TestPlaylistExplorationCreate:
    async def test__nominal(
        self,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id)

        response = await async_client.post(
            app.url_path_for("playlist_exploration_create"), json={"prompt": "calm and acoustic"}
        )

        assert response.status_code == status.HTTP_202_ACCEPTED
        response_data = response.json()
        assert response.headers["Location"] == app.url_path_for("job_get", job_id=response_data["id"])
        assert response.headers["Retry-After"] == str(app_settings.JOB_POLL_INTERVAL_SECONDS)
        assert response_data["kind"] == "playlist_exploration_create"
        assert response_data["input"] == {
            "provider": "spotify",
            "prompt": "calm and acoustic",
            "title": None,
            "playlist_limit": 10,
        }

    async def test__llm_budget_exceeded(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        # A budget of 0 forbids any paid job.
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal(0))
        _, week_end = get_period_bounds(LLMBudgetPeriod.WEEK, datetime.now(UTC))

        response = await async_client.post(app.url_path_for("playlist_exploration_create"), json={})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert response.headers["Retry-After"] == format_datetime(week_end, usegmt=True)
        assert (
            response.json()["detail"]
            == "The LLM quota of the period is used up: try again after the date in Retry-After"
        )


class TestPlaylistHistoryCreate:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("playlist_history_create")

    async def test__nominal(
        self,
        url: str,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY)

        response = await async_client.post(
            url, json={"genres": ["jazz"], "locales": ["fr"], "played_first_min": "2020-01-01", "limit": 50}
        )

        assert response.status_code == status.HTTP_202_ACCEPTED
        response_data = response.json()
        assert response.headers["Location"] == app.url_path_for("job_get", job_id=response_data["id"])
        assert response.headers["Retry-After"] == str(app_settings.JOB_POLL_INTERVAL_SECONDS)
        assert response_data["kind"] == "playlist_history_create"
        assert response_data["input"] == {
            "provider": "spotify",
            "title": None,
            "score_min": None,
            "score_max": None,
            "artist_name": None,
            "genres": ["jazz"],
            "moods": [],
            "locales": ["fr"],
            "played_first_min": "2020-01-01",
            "played_first_max": None,
            "played_last_min": None,
            "played_last_max": None,
            "allow_duplicate": False,
            "group_by_artists": False,
            "sort_by": "played_count",
            "limit": 50,
        }

    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ({"score_min": 8, "score_max": 3}, "score_min cannot be after score_max"),
            ({"played_first_min": "2024-01-01", "played_first_max": "2020-01-01"}, "played_first_min cannot be after"),
            ({"played_last_min": "2024-01-01", "played_last_max": "2020-01-01"}, "played_last_min cannot be after"),
            ({"locales": ["french"]}, "String should match pattern"),
            ({"locales": ["fr"] * 11}, "List should have at most 10 items"),
            ({"genres": ["rock"] * (len(GenreTag) + 1)}, f"List should have at most {len(GenreTag)} items"),
            ({"moods": ["chill"] * (len(MoodTag) + 1)}, f"List should have at most {len(MoodTag)} items"),
            ({"artist_name": "x" * 513}, "String should have at most 512 characters"),
            ({"artist_name": "Nina\x00Vale"}, "Text should not contain a NUL or a broken character"),
            ({"limit": 201}, "less than or equal to 200"),
        ],
        ids=[
            "score",
            "played_first",
            "played_last",
            "locale",
            "locales_count",
            "genres_count",
            "moods_count",
            "artist_name_length",
            "artist_name_unstorable",
            "limit",
        ],
    )
    async def test__body__invalid(
        self,
        url: str,
        access_token: str,
        async_client: AsyncClient,
        body: dict[str, object],
        message: str,
    ) -> None:
        response = await async_client.post(url, json=body)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert message in response.json()["errors"][0]["msg"]

    async def test__llm_budget_exceeded__free(
        self,
        url: str,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        # No LLM call: the budget does not apply.
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal(0))
        await UserTrackModelFactory.create_async(user_id=user.id, source=TrackSource.HISTORY)

        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_202_ACCEPTED

    async def test__library_empty(
        self,
        url: str,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "No track yet: import a streaming history first"
        response = await async_client.get(app.url_path_for("job_list"))
        assert response.json()["items"] == []


class TestPlaylistGet:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("playlist_get", playlist_id=str(uuid.uuid4())))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        first = await UserTrackModelFactory.create_entity_async(user_id=user.id, score=8)
        second = await UserTrackModelFactory.create_entity_async(user_id=user.id, score=None)
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="winter")
        playlist_db = await PlaylistModelFactory.create_async(
            user_id=user.id,
            type=PlaylistType.DISCOVERY,
            provider=MusicProvider.SPOTIFY,
            profile_id=profile_db.id,
            user_track_ids=[second.id, first.id],
        )

        response = await async_client.get(app.url_path_for("playlist_get", playlist_id=str(playlist_db.id)))

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "id": str(playlist_db.id),
            "title": playlist_db.title,
            "type": playlist_db.type,
            "provider": playlist_db.provider,
            "provider_id": playlist_db.provider_id,
            "url": f"https://open.spotify.com/playlist/{playlist_db.provider_id}",
            "cover_provider_id": second.track.provider_links[0].provider_id,
            "dominant_genre": playlist_db.dominant_genre,
            "prompt": playlist_db.prompt,
            "focus": playlist_db.focus,
            "verdict": None,
            "verdict_reason": None,
            "created_at": playlist_db.created_at.isoformat().replace("+00:00", "Z"),
            "reasoning": playlist_db.reasoning,
            "profile_id": str(profile_db.id),
            "profile_name": "winter",
            "tracks": [
                {
                    "id": str(user_track.id),
                    "name": user_track.track.name,
                    "artists": user_track.track.artists,
                    "album_name": user_track.track.album_name,
                    "score": score,
                    "provider_links": [
                        {
                            "provider": link.provider,
                            "provider_id": link.provider_id,
                            "url": f"https://open.spotify.com/track/{link.provider_id}",
                        }
                        for link in user_track.track.provider_links
                    ],
                }
                for user_track, score in ((second, None), (first, 8))
            ],
        }

    async def test__other_user__not_found(self, access_token: str, async_client: AsyncClient) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=(await UserModelFactory.create_async()).id)

        response = await async_client.get(app.url_path_for("playlist_get", playlist_id=str(playlist_db.id)))

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"] == "Playlist not found"


class TestPlaylistDelete:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.delete(app.url_path_for("playlist_delete", playlist_id=str(uuid.uuid4())))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__local_only(
        self,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        response = await async_client.delete(
            app.url_path_for("playlist_delete", playlist_id=str(playlist_db.id)),
            params={"include_remote": False},
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert await async_session_db.scalar(select(PlaylistModel)) is None

    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock")
    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        response = await async_client.delete(app.url_path_for("playlist_delete", playlist_id=str(playlist_db.id)))

        # Answered only once WireMock matched the removal from the library: anything else fails as a 502
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert await async_session_db.scalar(select(PlaylistModel)) is None

    @pytest.mark.wiremock("spotify")
    @pytest.mark.usefixtures("spotify_settings_wiremock")
    async def test__provider_failed__kept(
        self,
        spotify_wiremock: WireMockContext,
        async_session_db: AsyncSession,
        user: User,
        auth_token: OAuthProviderUserToken,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="DELETE",
            url_path="/me/library",
            status=403,
            json_body={"error": {"status": 403, "message": "Insufficient client scope"}},
        )
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        response = await async_client.delete(app.url_path_for("playlist_delete", playlist_id=str(playlist_db.id)))

        assert response.status_code == status.HTTP_502_BAD_GATEWAY
        assert response.json()["detail"] == "The provider failed: nothing was changed"
        assert await async_session_db.scalar(select(PlaylistModel)) is not None

    async def test__provider_not_connected(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)

        response = await async_client.delete(app.url_path_for("playlist_delete", playlist_id=str(playlist_db.id)))

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "The provider is not connected: connect it first"

    async def test__other_user__not_found(
        self,
        async_session_db: AsyncSession,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=(await UserModelFactory.create_async()).id)

        response = await async_client.delete(app.url_path_for("playlist_delete", playlist_id=str(playlist_db.id)))

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert await async_session_db.scalar(select(PlaylistModel)) is not None


class TestPlaylistVerdictSet:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.put(
            app.url_path_for("playlist_verdict_set", playlist_id=str(uuid.uuid4())), json={"verdict": "up"}
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("type", [PlaylistType.DISCOVERY, PlaylistType.EXPLORE])
    async def test__nominal(
        self,
        type: PlaylistType,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, type=type)

        response = await async_client.put(
            app.url_path_for("playlist_verdict_set", playlist_id=str(playlist_db.id)),
            json={"verdict": "down", "reason": "off_topic"},
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT
        response = await async_client.get(app.url_path_for("playlist_get", playlist_id=str(playlist_db.id)))
        assert (response.json()["verdict"], response.json()["verdict_reason"]) == ("down", "off_topic")
        response = await async_client.get(app.url_path_for("playlist_list"))
        item = response.json()["items"][0]
        assert (item["verdict"], item["verdict_reason"]) == ("down", "off_topic")

    async def test__changed__reason_dropped(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)
        url = app.url_path_for("playlist_verdict_set", playlist_id=str(playlist_db.id))
        await async_client.put(url, json={"verdict": "down", "reason": "off_topic"})

        response = await async_client.put(url, json={"verdict": "up"})

        assert response.status_code == status.HTTP_204_NO_CONTENT
        response = await async_client.get(app.url_path_for("playlist_get", playlist_id=str(playlist_db.id)))
        assert (response.json()["verdict"], response.json()["verdict_reason"]) == ("up", None)

    @pytest.mark.parametrize(
        "body",
        [{}, {"verdict": "meh"}, {"verdict": "down", "reason": "boring"}, {"verdict": "up", "reason": "off_topic"}],
        ids=["missing", "verdict", "reason", "reason_of_up"],
    )
    async def test__body__invalid(
        self,
        body: dict[str, str],
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)

        response = await async_client.put(
            app.url_path_for("playlist_verdict_set", playlist_id=str(playlist_db.id)), json=body
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    async def test__history(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.HISTORY)

        response = await async_client.put(
            app.url_path_for("playlist_verdict_set", playlist_id=str(playlist_db.id)), json={"verdict": "up"}
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["code"] == "playlist_verdict_not_applicable"

    async def test__other_user__not_found(
        self,
        async_session_db: AsyncSession,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(type=PlaylistType.DISCOVERY)

        response = await async_client.put(
            app.url_path_for("playlist_verdict_set", playlist_id=str(playlist_db.id)), json={"verdict": "up"}
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert await async_session_db.scalar(select(PlaylistVerdictModel)) is None


class TestPlaylistVerdictDelete:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.delete(
            app.url_path_for("playlist_verdict_delete", playlist_id=str(uuid.uuid4()))
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)
        await PlaylistVerdictModelFactory.create_async(user_id=user.id, playlist_id=playlist_db.id)
        other_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)
        await PlaylistVerdictModelFactory.create_async(user_id=user.id, playlist_id=other_db.id)

        response = await async_client.delete(
            app.url_path_for("playlist_verdict_delete", playlist_id=str(playlist_db.id))
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT
        playlist_ids = (await async_session_db.scalars(select(PlaylistVerdictModel.playlist_id))).all()
        assert playlist_ids == [other_db.id]

    async def test__no_verdict(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.DISCOVERY)

        response = await async_client.delete(
            app.url_path_for("playlist_verdict_delete", playlist_id=str(playlist_db.id))
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT

    async def test__other_user__not_found(
        self,
        async_session_db: AsyncSession,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        verdict_db = await PlaylistVerdictModelFactory.create_async()

        response = await async_client.delete(
            app.url_path_for("playlist_verdict_delete", playlist_id=str(verdict_db.playlist_id))
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert await async_session_db.scalar(select(PlaylistVerdictModel)) is not None
