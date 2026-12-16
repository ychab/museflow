import uuid
from collections.abc import AsyncGenerator
from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from museflow.application.outputs.storage import StoredPrefix
from museflow.infrastructure.adapters.storage.s3 import S3FileStorage
from museflow.infrastructure.resources import s3
from museflow.infrastructure.settings.s3 import S3Settings


@pytest.mark.s3_live
class TestS3FileStorageLive:
    """
    Live integration test against the real bucket of .env.

    It verifies what a local server can't: that the hosted service takes our region, signature and requests. It writes
    a few bytes for a random user, deleted at the end even when it fails.

    Requirements:
        - the S3_ settings in .env, those of a development bucket: the ones of the shell are ignored, as pytest sets
          them to the local server;
        - the test database, as any integration test (`make up-db`).

    To run:
        uv run pytest ./tests/integration/live/s3 --s3-live --no-cov
    """

    @pytest.fixture
    def user_id(self) -> uuid.UUID:
        return uuid.uuid4()

    @pytest.fixture
    async def s3_file_storage_live(
        self,
        user_id: uuid.UUID,
        monkeypatch: pytest.MonkeyPatch,
    ) -> AsyncGenerator[S3FileStorage]:
        for name in S3Settings.model_fields:
            monkeypatch.delenv(f"S3_{name}", raising=False)
        monkeypatch.setattr(s3, "s3_settings", S3Settings())
        file_storage = S3FileStorage(s3.create_s3_store_from_settings())

        yield file_storage

        await file_storage.delete(user_id=user_id, prefix="")

    async def test__nominal(self, user_id: uuid.UUID, s3_file_storage_live: S3FileStorage) -> None:
        await s3_file_storage_live.put(user_id=user_id, key="history/live/a é+.json", content=b"[1]")
        await s3_file_storage_live.put(user_id=user_id, key="history/live/b.json", content=b"[2]")

        prefixes = await s3_file_storage_live.list_prefixes(
            "history", modified_before=datetime.now(UTC) + timedelta(minutes=1)
        )

        assert await s3_file_storage_live.get(user_id=user_id, key="history/live/a é+.json") == b"[1]"
        assert StoredPrefix(user_id=user_id, prefix="history/live") in prefixes
        assert await s3_file_storage_live.delete(user_id=user_id, prefix="history/live") == 2
        assert await s3_file_storage_live.list_keys(user_id=user_id, prefix="") == []
