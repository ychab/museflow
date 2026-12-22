from abc import ABC
from abc import abstractmethod

from museflow.application.inputs.history import StreamingHistoryEntryInput
from museflow.application.inputs.history import StreamingHistoryFileStats


class ProviderStreamingHistoryPort(ABC):
    @property
    @abstractmethod
    def file_pattern(self) -> str:
        """Shell-style pattern (`fnmatch`) of the names of the provider's streaming history files in an export."""

    @abstractmethod
    async def parse_file(
        self,
        content: bytes,
        min_ms_played: int,
        max_entries: int,
    ) -> tuple[list[StreamingHistoryEntryInput], StreamingHistoryFileStats]:
        """Parses the content of one streaming history file.

        Raises:
            StreamingHistoryInvalidFormatError: If the content is not a valid streaming history file.
            StreamingHistoryTooLargeError: If it holds more than `max_entries` plays and skips.
        """
