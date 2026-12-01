import uuid
from collections.abc import Iterator
from datetime import UTC
from datetime import datetime
from pathlib import Path
from unittest import mock

import pytest

from museflow.infrastructure.adapters.storage.local import LocalFileStorage


class TestLocalFileStorage:
    @pytest.fixture
    def file_storage(self, tmp_path: Path) -> LocalFileStorage:
        return LocalFileStorage(root=tmp_path / "storage")

    @pytest.mark.parametrize(
        "key",
        [
            pytest.param("", id="empty"),
            pytest.param("/etc/passwd", id="absolute"),
            pytest.param("../other/a.json", id="parent"),
            pytest.param("history/../../other/a.json", id="parent_nested"),
        ],
    )
    async def test__key__invalid(self, file_storage: LocalFileStorage, key: str) -> None:
        with pytest.raises(ValueError, match="Invalid storage key"):
            await file_storage.put(user_id=uuid.uuid4(), key=key, content=b"[]")

    async def test__prefix__empty__every_file_of_the_user(self, file_storage: LocalFileStorage) -> None:
        user_id = uuid.uuid4()
        await file_storage.put(user_id=user_id, key="a.json", content=b"[]")

        assert await file_storage.list_keys(user_id=user_id, prefix="") == ["a.json"]

    async def test__key__symbolic_link_outside(self, file_storage: LocalFileStorage, tmp_path: Path) -> None:
        user_id = uuid.uuid4()
        user_root = tmp_path / "storage" / str(user_id)
        user_root.mkdir(parents=True)
        (user_root / "escape").symlink_to(tmp_path)

        with pytest.raises(ValueError, match="Invalid storage key"):
            await file_storage.get(user_id=user_id, key="escape/a.json")

    async def test__list_prefixes__no_root(self, file_storage: LocalFileStorage) -> None:
        assert await file_storage.list_prefixes("history", modified_before=datetime.now(UTC)) == []

    @pytest.fixture
    def mock_files(self, tmp_path: Path) -> Iterator[mock.Mock]:
        # A file gone between its listing and its date: the job it belongs to deleted it meanwhile
        with mock.patch.object(LocalFileStorage, "_files", return_value=[tmp_path / "gone.json"]) as patched:
            yield patched

    async def test__list_prefixes__file_deleted_meanwhile__skipped(
        self,
        file_storage: LocalFileStorage,
        mock_files: mock.Mock,
        tmp_path: Path,
    ) -> None:
        (tmp_path / "storage" / str(uuid.uuid4()) / "history" / "job").mkdir(parents=True)

        assert await file_storage.list_prefixes("history", modified_before=datetime.now(UTC)) == []

    async def test__list_prefixes__symbolic_links__skipped(
        self, file_storage: LocalFileStorage, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside"
        (outside / "job").mkdir(parents=True)
        linked_user_root = tmp_path / "storage" / str(uuid.uuid4())
        linked_user_root.mkdir(parents=True)
        (linked_user_root / "history").symlink_to(outside)
        folder_user_history = tmp_path / "storage" / str(uuid.uuid4()) / "history"
        folder_user_history.mkdir(parents=True)
        (folder_user_history / "job").symlink_to(outside / "job")
        (outside / "history" / "job").mkdir(parents=True)
        (tmp_path / "storage" / str(uuid.uuid4())).symlink_to(outside)

        assert await file_storage.list_prefixes("history", modified_before=datetime.now(UTC)) == []
