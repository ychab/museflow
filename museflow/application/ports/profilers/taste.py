from abc import ABC
from abc import abstractmethod
from typing import Any

from museflow.domain.enums import Locale
from museflow.domain.value_objects.llm import LLMUsage
from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.domain.value_objects.taste import TasteProfileData


class TasteProfilerPort(ABC):
    @property
    @abstractmethod
    def display_name(self) -> str: ...

    @property
    @abstractmethod
    def logic_version(self) -> str: ...

    @property
    @abstractmethod
    def profiler_metadata(self) -> dict[str, Any]: ...

    @abstractmethod
    def pop_usages(self) -> list[LLMUsage]:
        """Tokens and cost of the calls made since the last pop, per step and model; the next pop starts afresh.

        A use case saves what it pops: what it popped is never handed over again, so a run never counts a call twice.
        """
        ...

    @abstractmethod
    async def build_profile_segment(self, period: ListeningPeriod, locale: Locale) -> TasteProfileData:
        """Analyze the tracks most played during a listening period and return a partial taste profile.

        Args:
            locale: The language of the prose the model writes, here the era labels.
        """

    @abstractmethod
    async def merge_profiles(
        self,
        foundation: TasteProfileData,
        new_segment: TasteProfileData,
        segment_weight: float,
        locale: Locale,
    ) -> TasteProfileData:
        """Merge new_segment into the existing foundation profile.

        Args:
            segment_weight: the segment's share of the core identity, between 0 and 1.
            locale: The language of the prose the model writes, here the label of two eras made one.
        """

    @abstractmethod
    async def reflect_on_profile(self, profile: TasteProfileData, locale: Locale) -> TasteProfileData:
        """Final psychographic pass.

        Args:
            locale: The language of the prose the model writes: the summary, the archetypes, the insights.
        """

    @abstractmethod
    async def close(self) -> None: ...
