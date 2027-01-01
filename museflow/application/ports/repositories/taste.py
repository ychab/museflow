import uuid
from abc import ABC
from abc import abstractmethod
from typing import Any

from museflow.domain.entities.taste import TasteProfile
from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.domain.value_objects.taste import TasteProfileCheckpoint
from museflow.domain.value_objects.taste import TasteProfileData


class TasteProfileRepository(ABC):
    @abstractmethod
    async def get_list(self, user_id: uuid.UUID, limit: int | None = None, offset: int = 0) -> list[TasteProfile]:
        """Return the user's profiles, the last updated first.

        `limit` and `offset` page them; no limit returns them all.
        """
        ...

    @abstractmethod
    async def count(self, user_id: uuid.UUID) -> int: ...

    @abstractmethod
    async def get(self, user_id: uuid.UUID, name: str) -> TasteProfile | None: ...

    @abstractmethod
    async def get_default(self, user_id: uuid.UUID) -> TasteProfile | None: ...

    @abstractmethod
    async def set_default(self, user_id: uuid.UUID, name: str) -> bool:
        """Moves the default to the named profile.

        Returns:
            False when the user has no profile of that name. The former default has lost its flag by then: the caller
            must roll back.
        """
        ...

    @abstractmethod
    async def upsert(self, profile: TasteProfile) -> TasteProfile:
        """Saves the profile, whatever its `is_default`: a new one is the default when the user has none, an existing
        one keeps its flag.
        """
        ...

    @abstractmethod
    async def delete(self, user_id: uuid.UUID, name: str) -> bool:
        """Deletes the profile; the most recently created one left takes over a default deleted."""
        ...

    @abstractmethod
    async def upsert_checkpoint(
        self,
        user_id: uuid.UUID,
        name: str,
        title: str,
        logic_version: str,
        profiler_metadata: dict[str, Any],
        tracks_count: int,
        rated_only: bool,
        profile_data: TasteProfileData,
        batch_index: int,
        periods: list[ListeningPeriod] | None,
    ) -> None:
        """Saves the profile merged so far, marking it building. Its default flag follows the rule of `upsert`.

        Args:
            periods: The periods of the build, given with its first checkpoint only: None keeps those saved, which
                weigh megabytes and never change.
        """
        ...

    @abstractmethod
    async def get_checkpoint(self, user_id: uuid.UUID, name: str) -> TasteProfileCheckpoint | None: ...
