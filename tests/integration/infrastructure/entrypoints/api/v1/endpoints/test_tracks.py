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

from museflow.application.inputs.enrich import EnrichTracksJobInput
from museflow.domain.entities.user import User
from museflow.domain.enums import GenreTag
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import MoodTag
from museflow.domain.enums import TrackSource
from museflow.domain.utils.llm import get_period_bounds
from museflow.infrastructure.adapters.database.models import TrackModel
from museflow.infrastructure.adapters.storage.local import LocalFileStorage
from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.api.main import app

from tests.integration.factories.models.job import JobModelFactory
from tests.integration.factories.models.llm import LLMUsageModelFactory
from tests.integration.factories.models.track import TrackModelFactory
from tests.integration.factories.models.user import UserModelFactory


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
        airbag_db = await TrackModelFactory.create_async(user_id=user.id, name="Airbag", played_count=2)
        creep_db = await TrackModelFactory.create_async(user_id=user.id, name="Creep")
        lucky_db = await TrackModelFactory.create_async(user_id=user.id, name="Lucky")

        first_response = await async_client.get(url, params={"provider": "spotify", "limit": 2})
        # Sorted before the first page: an offset would answer Creep again
        await TrackModelFactory.create_async(user_id=user.id, name="Abc")
        next_response = await async_client.get(
            url, params={"provider": "spotify", "limit": 2, "cursor": first_response.json()["next_cursor"]}
        )

        assert first_response.status_code == status.HTTP_200_OK
        first_data = first_response.json()
        assert [item["id"] for item in first_data["items"]] == [str(airbag_db.id), str(creep_db.id)]
        assert first_data["items"][0] == {
            "id": str(airbag_db.id),
            "name": "Airbag",
            "artists": airbag_db.artists,
            "album_name": airbag_db.album_name,
            "played_count": 2,
            "score": airbag_db.score,
            "genres": [],
            "moods": [],
            "locales": None,
            "provider_links": airbag_db.provider_links,
        }
        assert next_response.status_code == status.HTTP_200_OK
        next_data = next_response.json()
        assert [item["id"] for item in next_data["items"]] == [str(lucky_db.id)]
        assert next_data["next_cursor"] is None

    async def test__filters(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        rain_db = await TrackModelFactory.create_async(
            user_id=user.id, name="Purple Rain", artists=["Nina Vale"], source=TrackSource.HISTORY
        )
        await TrackModelFactory.create_async(
            user_id=user.id, name="Purple Rain", artists=["Nina Vale"], source=TrackSource.DISCOVERY
        )
        await TrackModelFactory.create_async(
            user_id=user.id, name="Purple Rain", artists=["Otto Brune"], source=TrackSource.HISTORY
        )
        await TrackModelFactory.create_async(
            user_id=user.id, name="Sunny Day", artists=["Nina Vale"], source=TrackSource.HISTORY
        )

        response = await async_client.get(
            url, params={"provider": "spotify", "artist": "nina", "name": "rain", "source": "history"}
        )

        assert response.status_code == status.HTTP_200_OK
        assert [item["id"] for item in response.json()["items"]] == [str(rain_db.id)]

    async def test__tags(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        await TrackModelFactory.create_async(
            user_id=user.id,
            name="Airbag",
            genres=[GenreTag.ROCK, GenreTag.POST_ROCK],
            moods=[MoodTag.DARK],
            locales=["en", "fr"],
        )
        await TrackModelFactory.create_async(
            user_id=user.id,
            name="Instrumental",
            genres=[GenreTag.JAZZ, GenreTag.BEBOP],
            moods=[MoodTag.DARK],
            locales=[],
        )
        await TrackModelFactory.create_async(user_id=user.id, name="Not enriched", genres=[], moods=[], locales=None)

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

    # The second one is base64 JSON, but a key without its ID
    @pytest.mark.parametrize("cursor", ["not-a-cursor", "eyJuYW1lIjogIkNyZWVwIn0"], ids=["not_base64", "no_id"])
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

    async def test__other_user(self, url: str, access_token: str, async_client: AsyncClient) -> None:
        other_user_db = await UserModelFactory.create_async()
        await TrackModelFactory.create_async(user_id=other_user_db.id)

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
        tracks_db = await TrackModelFactory.create_batch_async(size=2, user_id=user.id)
        kept_db = await TrackModelFactory.create_async(user_id=user.id)
        other_user_db = await UserModelFactory.create_async()
        other_db = await TrackModelFactory.create_async(user_id=other_user_db.id)

        response = await async_client.post(
            url,
            json={"provider": "spotify", "track_ids": [str(track_db.id) for track_db in [*tracks_db, other_db]]},
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"deleted_count": 2}
        remaining_ids = set((await async_session_db.execute(select(TrackModel.id))).scalars())
        assert {kept_db.id, other_db.id} <= remaining_ids
        assert not {track_db.id for track_db in tracks_db} & remaining_ids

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

    async def test__not_authenticated(self, url: str, zip_archive: bytes, async_client: AsyncClient) -> None:
        response = await async_client.post(url, files={"archive": ("export.zip", zip_archive, "application/zip")})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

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
            data={"min_duration_played": "30", "purge": "true"},
        )

        assert response.status_code == status.HTTP_202_ACCEPTED
        response_data = response.json()
        job_id = response_data["id"]
        assert response.headers["Location"] == app.url_path_for("job_get", job_id=job_id)
        assert response.headers["Retry-After"] == str(app_settings.JOB_POLL_INTERVAL_SECONDS)
        assert response_data["kind"] == "track_history_import"
        assert response_data["status"] == JobStatus.PENDING
        assert response_data["input"] == {"provider": "spotify", "min_ms_played": 30_000, "purge": True}
        assert response_data["result"] is None
        # Stored as is: the worker extracts it
        archive_key = f"history/{job_id}/archive.zip"
        assert await file_storage.get(user_id=user.id, key=archive_key) == zip_archive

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


class TestTrackEnrich:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("track_enrich")

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        await TrackModelFactory.create_async(user_id=user.id)

        response = await async_client.post(url, json={"fields": ["mood", "genre", "mood"]})

        assert response.status_code == status.HTTP_202_ACCEPTED
        response_data = response.json()
        assert response.headers["Location"] == app.url_path_for("job_get", job_id=response_data["id"])
        assert response.headers["Retry-After"] == str(app_settings.JOB_POLL_INTERVAL_SECONDS)
        assert response_data["kind"] == "track_enrich"
        assert response_data["status"] == JobStatus.PENDING
        assert response_data["input"] == {"fields": ["genre", "mood"], "reset": False}
        assert response_data["result"] is None

    async def test__fields__default_all(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await TrackModelFactory.create_async(user_id=user.id)

        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json()["input"] == {"fields": ["genre", "locale", "mood"], "reset": False}

    async def test__reset(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        async_session_db: AsyncSession,
    ) -> None:
        track_db = await TrackModelFactory.create_async(user_id=user.id, genres=[GenreTag.JAZZ])

        response = await async_client.post(url, json={"fields": ["genre"], "reset": True})

        assert response.status_code == status.HTTP_202_ACCEPTED
        assert response.json()["input"] == {"fields": ["genre"], "reset": True}
        await async_session_db.refresh(track_db)
        assert track_db.genres == []

    @pytest.mark.parametrize("fields", [[], ["tempo"]], ids=["empty", "unknown"])
    async def test__fields__invalid(
        self,
        url: str,
        fields: list[str],
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.post(url, json={"fields": fields})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    async def test__llm_budget_exceeded(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        # The default budget of the week: $2.
        await LLMUsageModelFactory.create_async(user_id=user.id, cost=Decimal("2.0625"))
        _, week_end = get_period_bounds(LLMBudgetPeriod.WEEK, datetime.now(UTC))

        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert response.headers["Retry-After"] == format_datetime(week_end, usegmt=True)
        assert (
            response.json()["detail"]
            == "The LLM quota of the period is used up: try again after the date in Retry-After"
        )
        assert "2.0625" not in response.text

        response = await async_client.get(app.url_path_for("job_list"))
        assert response.json()["items"] == []

    async def test__already_active(self, url: str, user: User, access_token: str, async_client: AsyncClient) -> None:
        await JobModelFactory.create_async(
            user_id=user.id,
            kind=JobKind.TRACK_ENRICH,
            status=JobStatus.PENDING,
            input=EnrichTracksJobInput().model_dump(mode="json"),
        )

        response = await async_client.post(url, json={})

        assert response.status_code == status.HTTP_409_CONFLICT

    async def test__no_track_to_enrich(
        self,
        url: str,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await TrackModelFactory.create_async(user_id=user.id, genres=[GenreTag.JAZZ])

        response = await async_client.post(url, json={"fields": ["genre"]})

        assert response.status_code == status.HTTP_409_CONFLICT
        assert (
            response.json()["detail"]
            == "No track lacks these fields: import tracks, or send reset to enrich them again"
        )
        response = await async_client.get(app.url_path_for("job_list"))
        assert response.json()["items"] == []
