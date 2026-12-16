import asyncio
import logging
import uuid
from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest
from obstore.exceptions import PermissionDeniedError
from obstore.store import S3Store

from museflow.application.outputs.storage import StoredPrefix
from museflow.domain.entities.user import User
from museflow.domain.exceptions import FileStorageKeyNotFoundError
from museflow.domain.exceptions import FileStorageUnavailableError
from museflow.infrastructure.adapters.storage.s3 import S3FileStorage


class TestS3FileStorage:
    async def test__nominal(self, user: User, s3_file_storage: S3FileStorage, s3_store: S3Store) -> None:
        await s3_file_storage.put(user_id=user.id, key="history/batch/b é+%20.json", content=b"[2]")
        await s3_file_storage.put(user_id=user.id, key="history/batch/a.json", content=b"[1]")
        await s3_file_storage.put(user_id=user.id, key="history/batch2/c.json", content=b"[3]")

        stored = await s3_store.get_async(f"{user.id}/history/batch/a.json")
        assert bytes(await stored.bytes_async()) == b"[1]"
        assert await s3_file_storage.get(user_id=user.id, key="history/batch/b é+%20.json") == b"[2]"
        assert await s3_file_storage.list_keys(user_id=user.id, prefix="history/batch") == [
            "history/batch/a.json",
            "history/batch/b é+%20.json",
        ]

        # A folder, not the start of a name: `batch2` stays
        assert await s3_file_storage.delete(user_id=user.id, prefix="history/batch") == 2
        assert await s3_file_storage.list_keys(user_id=user.id, prefix="") == ["history/batch2/c.json"]

    async def test__put__replaces(self, user: User, s3_file_storage: S3FileStorage) -> None:
        await s3_file_storage.put(user_id=user.id, key="history/a.json", content=b"[1]")
        await s3_file_storage.put(user_id=user.id, key="history/a.json", content=b"[2]")

        assert await s3_file_storage.get(user_id=user.id, key="history/a.json") == b"[2]"

    async def test__users__isolated(self, user: User, s3_file_storage: S3FileStorage) -> None:
        other_user_id = uuid.uuid4()
        await s3_file_storage.put(user_id=other_user_id, key="history/a.json", content=b"[1]")

        assert await s3_file_storage.list_keys(user_id=user.id, prefix="history") == []
        assert await s3_file_storage.delete(user_id=user.id, prefix="history") == 0
        with pytest.raises(FileStorageKeyNotFoundError, match="No file found for key: history/a.json"):
            await s3_file_storage.get(user_id=user.id, key="history/a.json")

        assert await s3_file_storage.list_keys(user_id=other_user_id, prefix="history") == ["history/a.json"]

    async def test__list_prefixes__nominal(
        self,
        user: User,
        s3_file_storage: S3FileStorage,
        s3_store: S3Store,
    ) -> None:
        other_user_id = uuid.uuid4()
        await s3_file_storage.put(user_id=user.id, key="history/old/a.json", content=b"[1]")
        await s3_file_storage.put(user_id=user.id, key="history/old/nested/b.json", content=b"[2]")
        await s3_file_storage.put(user_id=user.id, key="history/loose.json", content=b"[3]")
        await s3_file_storage.put(user_id=other_user_id, key="history/old/a.json", content=b"[4]")
        await s3_file_storage.put(user_id=other_user_id, key="other/old/a.json", content=b"[5]")
        await s3_store.put_async("not-a-user/history/old/a.json", b"[6]")

        now = datetime.now(UTC)
        prefixes = await s3_file_storage.list_prefixes("history", modified_before=now + timedelta(minutes=1))
        older_prefixes = await s3_file_storage.list_prefixes("history", modified_before=now - timedelta(minutes=1))

        assert len(prefixes) == 2
        assert set(prefixes) == {
            StoredPrefix(user_id=user.id, prefix="history/old"),
            StoredPrefix(user_id=other_user_id, prefix="history/old"),
        }
        assert older_prefixes == []

    async def test__list_prefixes__newest_file(
        self,
        user: User,
        s3_file_storage: S3FileStorage,
        s3_store: S3Store,
    ) -> None:
        # The last file written is not the last one listed
        await s3_file_storage.put(user_id=user.id, key="history/job/b.json", content=b"[1]")
        # The dates of the bucket alone, in milliseconds: neither its clock nor its rounding is the test's
        oldest = await s3_store.head_async(f"{user.id}/history/job/b.json")
        between = oldest["last_modified"] + timedelta(milliseconds=1)
        await asyncio.sleep(0.01)
        await s3_file_storage.put(user_id=user.id, key="history/job/a.json", content=b"[2]")

        assert await s3_file_storage.list_prefixes("history", modified_before=between) == []

    async def test__unreachable(
        self,
        user: User,
        unavailable_s3_store: S3Store,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        file_storage = S3FileStorage(unavailable_s3_store)

        with caplog.at_level(logging.WARNING), pytest.raises(FileStorageUnavailableError):
            await file_storage.put(user_id=user.id, key="history/a.json", content=b"[1]")

        assert caplog.records[-1].getMessage() == "The file storage failed"

    async def test__wrong_key(self, user: User, s3_store: S3Store) -> None:
        store = S3Store(
            config={**s3_store.config, "secret_access_key": "wrong"},
            client_options=s3_store.client_options,
        )

        with pytest.raises(FileStorageUnavailableError) as exc_info:
            await S3FileStorage(store).get(user_id=user.id, key="history/a.json")

        assert isinstance(exc_info.value.__cause__, PermissionDeniedError)

    async def test__bucket__not_found(self, user: User, s3_store: S3Store) -> None:
        store = S3Store(
            config={**s3_store.config, "bucket": "unknown"},
            client_options=s3_store.client_options,
        )

        with pytest.raises(FileStorageUnavailableError) as exc_info:
            await S3FileStorage(store).put(user_id=user.id, key="history/a.json", content=b"[1]")

        assert isinstance(exc_info.value.__cause__, FileNotFoundError)
