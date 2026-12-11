import uuid
from abc import ABC
from abc import abstractmethod

from museflow.domain.value_objects.track import TrackRejection
from museflow.domain.value_objects.track import TrackRejectionRule
from museflow.domain.value_objects.track import TrackSkip


class TrackSkipRepository(ABC):
    """The listens a user cut short, kept to tell the tracks they probably dislike."""

    @abstractmethod
    async def bulk_create(self, skips: list[TrackSkip]) -> int:
        """Saves the skips, leaving out those already saved (same user, track and time); returns how many were new."""

    @abstractmethod
    async def get_rejections(
        self,
        user_id: uuid.UUID,
        rule: TrackRejectionRule,
        fingerprints: list[str] | None = None,
        limit: int | None = None,
    ) -> list[TrackRejection]:
        """The tracks the user skipped as often as the rule says and never played, the most skipped first.

        Args:
            fingerprints: only these tracks, when given.
        """

    @abstractmethod
    async def purge(self, user_id: uuid.UUID) -> None: ...
