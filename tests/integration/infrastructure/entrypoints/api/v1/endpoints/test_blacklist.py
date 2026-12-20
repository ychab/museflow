import uuid

from fastapi import status
from httpx import AsyncClient

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.domain.entities.user import User
from museflow.domain.utils.text import normalize_text
from museflow.infrastructure.adapters.database.models.blacklist import BlacklistedArtistModel
from museflow.infrastructure.adapters.database.models.blacklist import BlacklistedTrackModel
from museflow.infrastructure.entrypoints.api.main import app

from tests.integration.factories.models.blacklist import BlacklistedArtistModelFactory
from tests.integration.factories.models.blacklist import BlacklistedTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TestBlacklistArtistList:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("blacklist_artist_list"))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        artists_db = [await BlacklistedArtistModelFactory.create_async(user_id=user.id) for _ in range(3)]

        response = await async_client.get(app.url_path_for("blacklist_artist_list"), params={"limit": 2, "offset": 1})

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        # The newest first: the page skips the newest one, the total counts every page
        assert [item["id"] for item in response_data["items"]] == [str(artists_db[1].id), str(artists_db[0].id)]
        assert (response_data["total"], response_data["limit"], response_data["offset"]) == (3, 2, 1)
        assert response_data["items"][0] == {
            "id": str(artists_db[1].id),
            "artist_name": artists_db[1].artist_name,
            "created_at": artists_db[1].created_at.isoformat().replace("+00:00", "Z"),
        }

    async def test__other_user(self, access_token: str, async_client: AsyncClient) -> None:
        await BlacklistedArtistModelFactory.create_async(user_id=(await UserModelFactory.create_async()).id)

        response = await async_client.get(app.url_path_for("blacklist_artist_list"))

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


class TestBlacklistTrackList:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("blacklist_track_list"))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        tracks_db = [await BlacklistedTrackModelFactory.create_async(user_id=user.id) for _ in range(3)]

        response = await async_client.get(app.url_path_for("blacklist_track_list"), params={"limit": 2, "offset": 1})

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        # The newest first: the page skips the newest one, the total counts every page
        assert [item["id"] for item in response_data["items"]] == [str(tracks_db[1].id), str(tracks_db[0].id)]
        assert (response_data["total"], response_data["limit"], response_data["offset"]) == (3, 2, 1)
        assert response_data["items"][0] == {
            "id": str(tracks_db[1].id),
            "name": tracks_db[1].name,
            "artist_name": tracks_db[1].artist_name,
            "created_at": tracks_db[1].created_at.isoformat().replace("+00:00", "Z"),
        }

    async def test__other_user(self, access_token: str, async_client: AsyncClient) -> None:
        await BlacklistedTrackModelFactory.create_async(user_id=(await UserModelFactory.create_async()).id)

        response = await async_client.get(app.url_path_for("blacklist_track_list"))

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


class TestBlacklistArtistAdd:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.post(app.url_path_for("blacklist_artist_add"), json={"artist_name": "Nina Vale"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        response = await async_client.post(
            app.url_path_for("blacklist_artist_add"), json={"artist_name": "  Nina Vale "}
        )

        assert response.status_code == status.HTTP_201_CREATED
        response_data = response.json()
        assert response_data["artist_name"] == "Nina Vale"
        artist_db = (await async_session_db.execute(select(BlacklistedArtistModel))).scalar_one()
        assert (str(artist_db.id), artist_db.user_id) == (response_data["id"], user.id)

    async def test__already_blacklisted(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        artist_db = await BlacklistedArtistModelFactory.create_async(
            user_id=user.id, artist_name="Nina Vale", fingerprint=normalize_text("Nina Vale")
        )

        response = await async_client.post(app.url_path_for("blacklist_artist_add"), json={"artist_name": "NINA VALE"})

        # The same entry, whatever the case: no duplicate, no conflict
        assert response.status_code == status.HTTP_201_CREATED
        assert response.json()["id"] == str(artist_db.id)
        assert len((await async_session_db.execute(select(BlacklistedArtistModel))).scalars().all()) == 1

    async def test__artist_name__longest(
        self,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        artist_name = "x" * 512

        response = await async_client.post(app.url_path_for("blacklist_artist_add"), json={"artist_name": artist_name})

        assert response.status_code == status.HTTP_201_CREATED
        artist_db = (await async_session_db.execute(select(BlacklistedArtistModel))).scalar_one()
        assert artist_db.artist_name == artist_name

    @pytest.mark.parametrize(
        "artist_name", ["", "   ", "x" * 513, "Nina\x00Vale"], ids=["empty", "blank", "too_long", "unstorable"]
    )
    async def test__artist_name__invalid(
        self,
        artist_name: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(app.url_path_for("blacklist_artist_add"), json={"artist_name": artist_name})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["errors"][0]["loc"] == ["body", "artist_name"]


class TestBlacklistTrackAdd:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.post(
            app.url_path_for("blacklist_track_add"), json={"name": "Blue Hour", "artist_name": "Nina Vale"}
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        response = await async_client.post(
            app.url_path_for("blacklist_track_add"), json={"name": "Blue Hour", "artist_name": "Nina Vale"}
        )

        assert response.status_code == status.HTTP_201_CREATED
        response_data = response.json()
        assert (response_data["name"], response_data["artist_name"]) == ("Blue Hour", "Nina Vale")
        track_db = (await async_session_db.execute(select(BlacklistedTrackModel))).scalar_one()
        assert (str(track_db.id), track_db.user_id) == (response_data["id"], user.id)

    @pytest.mark.parametrize("name", [" ", "Blue\x00Hour"], ids=["blank", "unstorable"])
    async def test__name__invalid(self, name: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.post(
            app.url_path_for("blacklist_track_add"), json={"name": name, "artist_name": "Nina Vale"}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["errors"][0]["loc"] == ["body", "name"]


class TestBlacklistRemove:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.delete(app.url_path_for("blacklist_remove", item_id=str(uuid.uuid4())))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__artist(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        artist_db = await BlacklistedArtistModelFactory.create_async(user_id=user.id)

        response = await async_client.delete(app.url_path_for("blacklist_remove", item_id=str(artist_db.id)))

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert await async_session_db.scalar(select(BlacklistedArtistModel)) is None

    async def test__track(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        track_db = await BlacklistedTrackModelFactory.create_async(user_id=user.id)

        response = await async_client.delete(app.url_path_for("blacklist_remove", item_id=str(track_db.id)))

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert await async_session_db.scalar(select(BlacklistedTrackModel)) is None

    async def test__other_user__not_found(
        self,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        artist_db = await BlacklistedArtistModelFactory.create_async(
            user_id=(await UserModelFactory.create_async()).id
        )

        response = await async_client.delete(app.url_path_for("blacklist_remove", item_id=str(artist_db.id)))

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"] == "Blacklist entry not found"
        assert await async_session_db.scalar(select(BlacklistedArtistModel)) is not None


class TestBlacklistPurge:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.delete(app.url_path_for("blacklist_purge"))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        await BlacklistedArtistModelFactory.create_async(user_id=user.id)
        await BlacklistedTrackModelFactory.create_batch_async(size=2, user_id=user.id)
        other_db = await BlacklistedArtistModelFactory.create_async(user_id=(await UserModelFactory.create_async()).id)

        response = await async_client.delete(app.url_path_for("blacklist_purge"))

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"deleted_count": 3}
        assert await async_session_db.scalar(select(BlacklistedTrackModel)) is None
        assert list(await async_session_db.scalars(select(BlacklistedArtistModel.id))) == [other_db.id]
