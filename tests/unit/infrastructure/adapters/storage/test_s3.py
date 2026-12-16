import uuid
from unittest import mock

import pytest
from obstore.store import S3Store

from museflow.infrastructure.adapters.storage.s3 import S3FileStorage


class TestS3FileStorage:
    async def test__key__other_user(self) -> None:
        store = mock.Mock(spec=S3Store)

        with pytest.raises(ValueError, match="Invalid storage key"):
            await S3FileStorage(store).get(user_id=uuid.uuid4(), key=f"../{uuid.uuid4()}/history/a.json")

        store.get_async.assert_not_called()
