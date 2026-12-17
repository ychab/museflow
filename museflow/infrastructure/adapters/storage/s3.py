import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from obstore.exceptions import BaseError
from obstore.store import S3Store

from museflow.application.outputs.storage import StoredPrefix
from museflow.application.ports.storage import FileStoragePort
from museflow.domain.exceptions import FileStorageKeyNotFoundError
from museflow.domain.exceptions import FileStorageUnavailableError
from museflow.infrastructure.adapters.storage.utils import to_relative_path

logger = logging.getLogger(__name__)


class S3FileStorage(FileStoragePort):
    """Stores each user's files under `<user_id>/<key>`, in a bucket of their own: nothing else is kept in it."""

    def __init__(self, store: S3Store) -> None:
        self._store = store

    async def put(self, user_id: uuid.UUID, key: str, content: bytes) -> None:
        path = self._resolve(user_id, key)
        with self._raise_unavailable():
            # One request, where a multipart upload bills each of its parts
            await self._store.put_async(path, content, use_multipart=False)

    async def get(self, user_id: uuid.UUID, key: str) -> bytes:
        path = self._resolve(user_id, key)
        with self._raise_unavailable():
            try:
                result = await self._store.get_async(path)
            except FileNotFoundError as e:
                raise FileStorageKeyNotFoundError(f"No file found for key: {key}") from e

            return bytes(await result.bytes_async())

    async def list_keys(self, user_id: uuid.UUID, prefix: str) -> list[str]:
        paths = await self._list_paths(user_id, prefix)
        return sorted(path.removeprefix(f"{user_id}/") for path in paths)

    async def delete(self, user_id: uuid.UUID, prefix: str) -> int:
        paths = await self._list_paths(user_id, prefix)

        if paths:
            with self._raise_unavailable():
                await self._store.delete_async(paths)

        return len(paths)

    async def list_prefixes(self, prefix: str, modified_before: datetime) -> list[StoredPrefix]:
        # The whole bucket, one request per 1,000 files: a listing folder by folder takes one per user and per upload,
        # and gives no date
        last_modified: dict[StoredPrefix, datetime] = {}

        with self._raise_unavailable():
            async for objects in self._store.list():
                for stored in objects:
                    if folder := self._to_stored_prefix(stored["path"], prefix):
                        last_modified[folder] = max(
                            stored["last_modified"], last_modified.get(folder, stored["last_modified"])
                        )

        return [folder for folder, date in last_modified.items() if date < modified_before]

    async def _list_paths(self, user_id: uuid.UUID, prefix: str) -> list[str]:
        directory = self._resolve(user_id, prefix, allow_empty=True)
        with self._raise_unavailable():
            return [stored["path"] async for objects in self._store.list(directory) for stored in objects]

    @staticmethod
    def _resolve(user_id: uuid.UUID, key: str, allow_empty: bool = False) -> str:
        return (str(user_id) / to_relative_path(key, allow_empty=allow_empty)).as_posix()

    @staticmethod
    def _to_stored_prefix(path: str, prefix: str) -> StoredPrefix | None:
        """The folder one level under the prefix that holds the file, None for a file out of any."""
        user_dir, _, key = path.partition("/")
        folder, _, file = key.removeprefix(f"{prefix}/").partition("/")
        if not key.startswith(f"{prefix}/") or not file:
            return None

        try:
            user_id = uuid.UUID(user_dir)
        except ValueError:
            return None  # not a user's folder

        return StoredPrefix(user_id=user_id, prefix=f"{prefix}/{folder}")

    @staticmethod
    @contextmanager
    def _raise_unavailable() -> Iterator[None]:
        try:
            yield
        except (BaseError, FileNotFoundError) as e:  # not found: the bucket itself, a missing key being caught before
            # The callers answer or retry without a word: the cause (an outage, a wrong key or bucket) is told here
            logger.warning("The file storage failed", exc_info=True)
            raise FileStorageUnavailableError("The file storage is unavailable") from e
