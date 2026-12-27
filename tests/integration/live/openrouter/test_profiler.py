from collections.abc import AsyncGenerator

import pytest

from museflow.application.ports.profiler import TasteProfilerPort
from museflow.domain.const import TASTE_TIMELINE_MAX_ERAS
from museflow.domain.enums import Locale
from museflow.domain.value_objects.taste import TasteEra
from museflow.domain.value_objects.taste import TasteProfileData
from museflow.domain.value_objects.taste import TechnicalFingerprint
from museflow.infrastructure.entrypoints.wiring import Wiring


@pytest.mark.openrouter_live
class TestOpenRouterProfilerLive:
    """The merge and the reflection, the segment step being covered in `test_schemas.py`."""

    @pytest.fixture
    async def openrouter_profiler_live(self, wiring: Wiring) -> AsyncGenerator[TasteProfilerPort]:
        async with wiring.build_profiler() as client:
            yield client

    @pytest.fixture
    def foundation(self) -> TasteProfileData:
        """A full timeline: the merge then always calls the model, and asks it to name the two oldest eras as one."""
        return TasteProfileData(
            taste_timeline=[
                TasteEra(
                    era_label="Hazy Downtempo",
                    started_on=f"{year}-01-01",
                    ended_on=f"{year}-12-31",
                    technical_fingerprint=TechnicalFingerprint(
                        energy=0.3, acousticness=0.2, rhythmic_complexity=0.4, atmospheric=0.8, instrumentalness=0.6
                    ),
                    dominant_moods=["chill", "introspective"],
                    periods=1,
                )
                for year in range(2000, 2000 + TASTE_TIMELINE_MAX_ERAS)
            ],
            core_identity={"electronic": 0.8, "ambient-electronic": 0.5, "chill": 0.6},
            current_vibe={"electronic": 0.7, "chill": 0.5},
            personality_archetype=None,
            life_phase_insights=[],
            musical_identity_summary=None,
            behavioral_traits={},
            discovery_style=None,
        )

    @pytest.fixture
    def new_segment(self) -> TasteProfileData:
        return TasteProfileData(
            taste_timeline=[
                TasteEra(
                    era_label="Peak-Time House",
                    started_on="2015-01-01",
                    ended_on="2015-12-31",
                    technical_fingerprint=TechnicalFingerprint(
                        energy=0.8, acousticness=0.1, rhythmic_complexity=0.3, atmospheric=0.3, instrumentalness=0.5
                    ),
                    dominant_moods=["energetic", "party"],
                    periods=1,
                ),
            ],
            core_identity={"electronic": 0.9, "house": 0.7, "party": 0.5},
            current_vibe={"house": 0.8, "energetic": 0.6},
            personality_archetype=None,
            life_phase_insights=[],
            musical_identity_summary=None,
            behavioral_traits={},
            discovery_style=None,
        )

    @pytest.fixture
    def merged_profile(self) -> TasteProfileData:
        """What the reflection reads: a few eras, its own fields still empty."""
        return TasteProfileData(
            taste_timeline=[
                TasteEra(
                    era_label="Guitar Melancholy",
                    started_on="2018-01-01",
                    ended_on="2019-12-31",
                    technical_fingerprint=TechnicalFingerprint(
                        energy=0.5, acousticness=0.5, rhythmic_complexity=0.4, atmospheric=0.6, instrumentalness=0.2
                    ),
                    dominant_moods=["melancholic", "introspective"],
                    periods=1,
                ),
                TasteEra(
                    era_label="Hazy Downtempo",
                    started_on="2020-01-01",
                    ended_on="2021-12-31",
                    technical_fingerprint=TechnicalFingerprint(
                        energy=0.3, acousticness=0.2, rhythmic_complexity=0.4, atmospheric=0.8, instrumentalness=0.6
                    ),
                    dominant_moods=["chill", "dark"],
                    periods=1,
                ),
                TasteEra(
                    era_label="Peak-Time House",
                    started_on="2022-01-01",
                    ended_on="2023-12-31",
                    technical_fingerprint=TechnicalFingerprint(
                        energy=0.8, acousticness=0.1, rhythmic_complexity=0.3, atmospheric=0.3, instrumentalness=0.5
                    ),
                    dominant_moods=["energetic", "party"],
                    periods=1,
                ),
            ],
            core_identity={"electronic": 0.8, "rock": 0.3, "house": 0.4, "chill": 0.4},
            current_vibe={"house": 0.8, "energetic": 0.6},
            personality_archetype=None,
            life_phase_insights=[],
            musical_identity_summary=None,
            behavioral_traits={},
            discovery_style=None,
        )

    async def test__merge_profiles__nominal(
        self,
        openrouter_profiler_live: TasteProfilerPort,
        foundation: TasteProfileData,
        new_segment: TasteProfileData,
    ) -> None:
        merged = await openrouter_profiler_live.merge_profiles(
            foundation, new_segment, segment_weight=0.25, locale=Locale.EN
        )

        # The merge can answer without the model: its usage proves the reply was asked for and read. Its two decisions
        # are judgments the code has a fallback for, so only the reply being read is checked
        assert openrouter_profiler_live.pop_usages()
        assert len(merged["taste_timeline"]) == TASTE_TIMELINE_MAX_ERAS

    async def test__reflect_on_profile__nominal(
        self,
        openrouter_profiler_live: TasteProfilerPort,
        merged_profile: TasteProfileData,
    ) -> None:
        profile = await openrouter_profiler_live.reflect_on_profile(merged_profile, Locale.EN)

        assert profile["personality_archetype"]
        assert profile["life_phase_insights"]
        assert profile["musical_identity_summary"]
        assert profile["discovery_style"]
        assert set(profile["behavioral_traits"]) == {
            "openness",
            "adventurousness",
            "nostalgia_bias",
            "rhythmic_dependency",
        }
