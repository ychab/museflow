import uuid
from collections.abc import AsyncIterator

from fastapi import status
from httpx import AsyncClient

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import pytest

from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobStatus
from museflow.domain.enums import MoodTag
from museflow.domain.enums import TrackSource
from museflow.infrastructure.adapters.database.models import JobModel
from museflow.infrastructure.adapters.database.models import UserTrackModel
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.entrypoints.api.main import app
from museflow.infrastructure.settings.app import app_settings

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.track import UserTrackModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.integration.utils.wiremock import WireMockContext


class TestTrackCoverList:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("track_cover_list")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"provider": "spotify", "ids": ["abc"]})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.wiremock("spotify")
    async def test__nominal(
        self,
        url: str,
        spotify_wiremock: WireMockContext,
        spotify_settings_wiremock: None,
        spotify_app_token_stub: None,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        spotify_wiremock.create_mapping(
            method="GET",
            url_path="/tracks",
            query_params={"ids": "7J5pB49l9ycy9ImB6D9hu0"},
            status=200,
            json_body={
                "tracks": [
                    {
                        "id": "7J5pB49l9ycy9ImB6D9hu0",
                        "album": {
                            "name": "Demo",
                            "images": [
                                {"url": "https://img.example.com/640.jpg", "width": 640},
                                {"url": "https://img.example.com/300.jpg", "width": 300},
                            ],
                        },
                    }
                ]
            },
        )

        response = await async_client.get(url, params={"provider": "spotify", "ids": ["7J5pB49l9ycy9ImB6D9hu0"]})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "provider": "spotify",
            "covers": {
                "7J5pB49l9ycy9ImB6D9hu0": {
                    "small": "https://img.example.com/300.jpg",
                    "large": "https://img.example.com/640.jpg",
                },
            },
        }

    async def test__ids__invalid(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        # A comma would slip another ID into the provider's request
        response = await async_client.get(url, params={"provider": "spotify", "ids": ["abc,def"]})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class TestTrackSearch:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("track_search")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url, params={"provider": "spotify"})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__pages__track_added_between(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        track_db = await TrackModelFactory.create_async(name="Airbag")
        airbag_db = await UserTrackModelFactory.create_async(user_id=user.id, track_id=track_db.id, played_count=2)
        creep_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Creep")
        lucky_db = await UserTrackModelFactory.create_async(user_id=user.id, name="Lucky")

        first_response = await async_client.get(url, params={"provider": "spotify", "limit": 2})
        # Sorted before the first page: an offset would answer Creep again
        await UserTrackModelFactory.create_async(user_id=user.id, name="Abc")
        next_response = await async_client.get(
            url, params={"provider": "spotify", "limit": 2, "cursor": first_response.json()["next_cursor"]}
        )

        assert first_response.status_code == status.HTTP_200_OK
        first_data = first_response.json()
        assert [item["id"] for item in first_data["items"]] == [str(airbag_db.id), str(creep_db.id)]
        assert first_data["items"][0] == {
            "id": str(airbag_db.id),
            "name": "Airbag",
            "artists": track_db.artists,
            "album_name": track_db.album_name,
            "played_count": 2,
            "score": airbag_db.score,
            "genres": [],
            "moods": [],
            "locales": None,
            "provider_links": [
                link | {"url": f"https://open.spotify.com/track/{link['provider_id']}"}
                for link in track_db.provider_links
            ],
        }
        assert next_response.status_code == status.HTTP_200_OK
        next_data = next_response.json()
        assert [item["id"] for item in next_data["items"]] == [str(lucky_db.id)]
        assert next_data["next_cursor"] is None

    async def test__filters(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        rain_db = await UserTrackModelFactory.create_async(
            user_id=user.id, name="Purple Rain", artists=["Nina Vale"], source=TrackSource.HISTORY
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, name="Purple Rain", artists=["Nina Vale"], source=TrackSource.DISCOVERY
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, name="Purple Rain", artists=["Otto Brune"], source=TrackSource.HISTORY
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, name="Sunny Day", artists=["Nina Vale"], source=TrackSource.HISTORY
        )

        response = await async_client.get(
            url, params={"provider": "spotify", "artist": "nina", "name": "rain", "source": "history"}
        )

        assert response.status_code == status.HTTP_200_OK
        assert [item["id"] for item in response.json()["items"]] == [str(rain_db.id)]

    async def test__tags(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        await UserTrackModelFactory.create_async(
            user_id=user.id,
            name="Airbag",
            genres=[GenreTag.ROCK, GenreTag.POST_ROCK],
            moods=[MoodTag.DARK],
            locales=["en", "fr"],
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id,
            name="Instrumental",
            genres=[GenreTag.JAZZ, GenreTag.BEBOP],
            moods=[MoodTag.DARK],
            locales=[],
        )
        await UserTrackModelFactory.create_async(
            user_id=user.id, name="Not enriched", genres=[], moods=[], locales=None
        )

        response = await async_client.get(url, params={"provider": "spotify"})

        assert response.status_code == status.HTTP_200_OK
        assert [(item["genres"], item["moods"], item["locales"]) for item in response.json()["items"]] == [
            (["rock", "post-rock"], ["dark"], ["en", "fr"]),
            (["jazz", "bebop"], ["dark"], []),
            ([], [], None),
        ]

    async def test__provider__missing(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    @pytest.mark.parametrize("field", ["name", "artist"])
    async def test__filter__unstorable(
        self,
        url: str,
        field: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.get(url, params={"provider": "spotify", field: "a\x00b"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["errors"][0]["loc"] == ["query", field]

    # The last two are base64 JSON: a key without its ID, one whose name holds a NUL
    @pytest.mark.parametrize(
        "cursor",
        [
            "not-a-cursor",
            "eyJuYW1lIjogIkNyZWVwIn0",
            "eyJuYW1lIjogImFcdTAwMDBiIiwgImlkIjogIjZmMWMxYzNlLTNhMGYtNGE1My05ZDM5LTBkOGY0YjdhMmYxMCJ9",
        ],
        ids=["not_base64", "no_id", "unstorable"],
    )
    async def test__cursor__invalid(
        self,
        url: str,
        cursor: str,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.get(url, params={"provider": "spotify", "cursor": cursor})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"] == "The cursor is invalid: start again from the first page"
        assert response.json()["code"] == "track_cursor_invalid"

    async def test__other_user(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        other_user_db = await UserModelFactory.create_async()
        await UserTrackModelFactory.create_async(user_id=other_user_db.id)

        response = await async_client.get(url, params={"provider": "spotify"})

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"items": [], "next_cursor": None}


class TestTrackBatchDelete:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("track_batch_delete")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.post(url, json={"provider": "spotify", "track_ids": [str(uuid.uuid4())]})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal__other_user_ignored(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        tracks_db = await UserTrackModelFactory.create_batch_async(size=2, user_id=user.id)
        kept_db = await UserTrackModelFactory.create_async(user_id=user.id)
        other_user_db = await UserModelFactory.create_async()
        other_db = await UserTrackModelFactory.create_async(user_id=other_user_db.id)

        response = await async_client.post(
            url,
            json={
                "provider": "spotify",
                "track_ids": [str(user_track_db.id) for user_track_db in [*tracks_db, other_db]],
            },
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"deleted_count": 2}
        remaining_ids = set((await async_session_db.execute(select(UserTrackModel.id))).scalars())
        assert {kept_db.id, other_db.id} <= remaining_ids
        assert not {user_track_db.id for user_track_db in tracks_db} & remaining_ids

    @pytest.mark.parametrize(
        "body",
        [
            {"track_ids": ["00000000-0000-0000-0000-000000000001"]},
            {"provider": "spotify", "track_ids": []},
            {"provider": "spotify", "track_ids": [str(uuid.UUID(int=i)) for i in range(501)]},
        ],
        ids=["provider_missing", "no_id", "too_many_ids"],
    )
    async def test__body__invalid(
        self,
        url: str,
        body: dict[str, object],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json=body)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class TestTrackStreamingHistoryImport:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("track_streaming_history_import")

    @pytest.mark.parametrize(
        ("headers", "code"),
        [
            ({"Content-Type": "multipart/form-data; boundary=boundary"}, "not_authenticated"),
            (
                {"Content-Type": "multipart/form-data; boundary=boundary", "Authorization": "Bearer not-a-token"},
                "access_token_invalid",
            ),
        ],
        ids=["no_token", "invalid_token"],
    )
    async def test__not_authenticated(
        self,
        url: str,
        headers: dict[str, str],
        code: str,
        async_client: AsyncClient,
    ) -> None:
        parts_read = 0

        async def upload() -> AsyncIterator[bytes]:
            nonlocal parts_read
            header = b'--boundary\r\nContent-Disposition: form-data; name="archive"; filename="export.zip"\r\n\r\n'
            for part in (header, *[b"x" * 65536] * 16, b"\r\n--boundary--\r\n"):
                parts_read += 1
                yield part

        response = await async_client.post(url, content=upload(), headers=headers)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["code"] == code
        # Refused before the body is read: an anonymous client can't make the API receive an upload
        assert parts_read == 0

    async def test__nominal(
        self,
        url: str,
        zip_archive: bytes,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        file_storage: LocalFileStorage,
    ) -> None:
        response = await async_client.post(
            url,
            files={"archive": ("my_spotify_data.zip", zip_archive, "application/zip")},
            # The client's threshold is ignored: the server decides what a play is
            data={"min_duration_played": "30", "purge": "true"},
        )

        assert response.status_code == status.HTTP_202_ACCEPTED
        response_data = response.json()
        job_id = response_data["id"]
        assert response.headers["Location"] == app.url_path_for("job_get", job_id=job_id)
        assert response.headers["Retry-After"] == str(app_settings.JOB_POLL_INTERVAL_SECONDS)
        assert response_data["kind"] == "track_history_import"
        assert response_data["status"] == JobStatus.PENDING
        assert response_data["input"] == {"provider": "spotify", "min_ms_played": 90_000, "purge": True}
        assert response_data["result"] is None
        # Stored as is: the worker extracts it
        archive_key = f"history/{job_id}/archive.zip"
        assert await file_storage.get(user_id=user.id, key=archive_key) == zip_archive

    @pytest.mark.usefixtures("unavailable_s3_store")
    async def test__storage_unavailable(
        self,
        url: str,
        zip_archive: bytes,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        response = await async_client.post(url, files={"archive": ("export.zip", zip_archive, "application/zip")})

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json()["code"] == "storage_unavailable"
        # No job without its file
        assert await async_session_db.scalar(select(func.count()).select_from(JobModel)) == 0

    @pytest.mark.parametrize(
        ("file_name", "content_type"),
        [("export.rar", "application/zip"), ("export.zip", "application/json")],
    )
    async def test__any_name_or_type(
        self,
        url: str,
        file_name: str,
        content_type: str,
        zip_archive: bytes,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        # The client chooses them, they prove nothing: the content is checked
        response = await async_client.post(url, files={"archive": (file_name, zip_archive, content_type)})

        assert response.status_code == status.HTTP_202_ACCEPTED

    @pytest.mark.parametrize(
        "content",
        [b'{"not": "a zip"}', b"PK\x03\x04 then anything but a zip"],
        ids=["signature", "unreadable"],
    )
    async def test__not_zip__content(
        self,
        url: str,
        content: bytes,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        file_storage: LocalFileStorage,
    ) -> None:
        # Named and typed as a zip, which proves nothing
        response = await async_client.post(url, files={"archive": ("export.zip", content, "application/zip")})

        assert response.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
        assert response.json()["detail"] == "The file is not a readable zip archive"
        assert await file_storage.list_keys(user_id=user.id, prefix="history") == []

    @pytest.mark.parametrize("zip_archive", [{"Spotify Account Data/Userdata.json": b"{}"}], indirect=True)
    async def test__no_history_file(
        self,
        url: str,
        zip_archive: bytes,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        file_storage: LocalFileStorage,
    ) -> None:
        response = await async_client.post(url, files={"archive": ("export.zip", zip_archive, "application/zip")})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"] == "The archive holds no streaming history file"
        assert await file_storage.list_keys(user_id=user.id, prefix="history") == []

    async def test__empty_zip(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        file_storage: LocalFileStorage,
    ) -> None:
        # What `zipfile` writes for an archive with no entry: its end-of-central-directory record alone
        content = b"PK\x05\x06" + bytes(18)

        response = await async_client.post(url, files={"archive": ("export.zip", content, "application/zip")})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert response.json()["detail"] == "The archive holds no file"
        assert await file_storage.list_keys(user_id=user.id, prefix="history") == []

    @pytest.mark.parametrize("zip_archive", [{"é.json": b"1"}], indirect=True)
    async def test__not_zip__directory_unreadable(
        self,
        url: str,
        zip_archive: bytes,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        # A name flagged UTF-8 that is not: opening the archive raises a UnicodeDecodeError, not a BadZipFile
        content = zip_archive.replace("é".encode(), b"\xff\xfe")

        response = await async_client.post(url, files={"archive": ("export.zip", content, "application/zip")})

        assert response.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE

    async def test__too_many_entries(
        self,
        url: str,
        zip_archive: bytes,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        file_storage: LocalFileStorage,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(app_settings, "HISTORY_UPLOAD_ARCHIVE_MAX_ENTRIES", 1)

        response = await async_client.post(url, files={"archive": ("export.zip", zip_archive, "application/zip")})

        assert response.status_code == status.HTTP_413_CONTENT_TOO_LARGE
        assert await file_storage.list_keys(user_id=user.id, prefix="history") == []

    async def test__already_active(
        self,
        url: str,
        zip_archive: bytes,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await JobModelFactory.create_async(user_id=user.id, status=JobStatus.PENDING)

        response = await async_client.post(url, files={"archive": ("export.zip", zip_archive, "application/zip")})

        assert response.status_code == status.HTTP_409_CONFLICT
