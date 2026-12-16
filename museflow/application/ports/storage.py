import uuid
from abc import ABC
from abc import abstractmethod
from datetime import datetime

from museflow.application.outputs.storage import StoredPrefix


class FileStoragePort(ABC):
    """Files kept for a user between their upload and their processing, e.g. a streaming history export.

    Every key belongs to one user: the storage keeps each user's files apart, so a caller can never reach another
    user's file, except a cleanup, which lists every user's (`list_prefixes`). A key is a relative path
    (`history/<batch>/file.json`), with `/` as the separator.

    Every method raises `FileStorageUnavailableError` when a remote storage can't be reached.
    """

    @abstractmethod
    async def put(self, user_id: uuid.UUID, key: str, content: bytes) -> None:
        """Writes the file, replacing any file with the same key."""

    @abstractmethod
    async def get(self, user_id: uuid.UUID, key: str) -> bytes:
        """Reads the file.

        Raises:
            FileStorageKeyNotFoundError: If no file has this key.
        """

    @abstractmethod
    async def list_keys(self, user_id: uuid.UUID, prefix: str) -> list[str]:
        """The keys under the prefix, sorted; none when the prefix holds no file."""

    @abstractmethod
    async def delete(self, user_id: uuid.UUID, prefix: str) -> int:
        """Deletes every file under the prefix and returns how many were deleted."""

    @abstractmethod
    async def list_prefixes(self, prefix: str, modified_before: datetime) -> list[StoredPrefix]:
        """The folders one level under the prefix, of every user, whose files were all last written before the date.

        For a cleanup only, never on a user's request: it is the one method that reaches across users.
        """
