from collections.abc import AsyncGenerator

import pytest

from museflow.application.ports.advisor import AdvisorPort
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.track import Track
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import Locale
from museflow.domain.value_objects.taste import DiscoveryArtistStrategy
from museflow.infrastructure.entrypoints.wiring import Wiring

from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.value_objects.discovery import ArtistSuggestedFactory
from tests.unit.factories.value_objects.discovery import DiscoveryArtistStrategyFactory


@pytest.mark.openrouter_live
class TestOpenRouterAdvisorLive:
    """
    Live integration tests against the real OpenRouter API.

    These tests verify that the OpenRouter API contract hasn't changed and that our
    Client Adapter correctly handles real-world responses.

    Requirements:
        - OPENROUTER_API_KEY set in env or .env file.
        - Network access to openrouter.ai.

    Warning:
        These tests are slow, depend on external services and spend real money. They are NOT run by default.

    To run:
        OPENROUTER_API_KEY=<KEY> uv run pytest ./tests/integration/live/openrouter --openrouter-live --no-cov
    """

    @pytest.fixture
    async def openrouter_advisor_live(self, wiring: Wiring) -> AsyncGenerator[AdvisorPort]:
        async with wiring.build_advisor() as client:
            yield client

    @pytest.fixture
    def discovery_strategy(self) -> DiscoveryArtistStrategy:
        return DiscoveryArtistStrategyFactory.build(
            strategy_label="French Touch",
            reasoning="Filtered, disco-infused French house, warm and made to dance to.",
            artists=[
                ArtistSuggestedFactory.build(
                    name="Daft Punk", sound="Filtered disco-house from the early 2000s", score=0.9
                ),
                ArtistSuggestedFactory.build(name="Justice", sound="Driving, distorted electro-house", score=0.8),
            ],
            suggested_playlist_name="Paris After Dark",
        )

    @pytest.fixture
    def discovery_candidates(self) -> dict[str, list[Track]]:
        return {
            "Daft Punk": [
                TrackFactory.build(
                    name="Digital Love", artists=["Daft Punk"], album_name="Discovery", album_year=2001
                ),
                TrackFactory.build(name="Voyager", artists=["Daft Punk"], album_name="Discovery", album_year=2001),
            ],
            "Justice": [
                TrackFactory.build(name="D.A.N.C.E.", artists=["Justice"], album_name="Cross", album_year=2007),
                TrackFactory.build(name="Genesis", artists=["Justice"], album_name="Cross", album_year=2007),
            ],
        }

    @pytest.fixture
    def exploration_candidates(self) -> dict[str, list[Track]]:
        # Album tracks only: the prompt asks to leave the hits out, which could leave nothing to pick
        return {
            "Radiohead": [
                TrackFactory.build(name="Let Down", artists=["Radiohead"], album_name="OK Computer", album_year=1997),
                TrackFactory.build(name="Lucky", artists=["Radiohead"], album_name="OK Computer", album_year=1997),
                TrackFactory.build(
                    name="The Tourist", artists=["Radiohead"], album_name="OK Computer", album_year=1997
                ),
            ],
            "Portishead": [
                TrackFactory.build(name="Roads", artists=["Portishead"], album_name="Dummy", album_year=1994),
                TrackFactory.build(name="Pedestal", artists=["Portishead"], album_name="Dummy", album_year=1994),
                TrackFactory.build(name="Biscuit", artists=["Portishead"], album_name="Dummy", album_year=1994),
            ],
        }

    @pytest.fixture
    def liked_tracks(self) -> dict[str, list[Track]]:
        return {
            "Radiohead": [
                TrackFactory.build(
                    name="Karma Police", artists=["Radiohead"], album_name="OK Computer", album_year=1997
                )
            ],
            "Portishead": [
                TrackFactory.build(name="Glory Box", artists=["Portishead"], album_name="Dummy", album_year=1994)
            ],
        }

    @pytest.fixture
    def tracks_kept(self) -> list[Track]:
        return [
            TrackFactory.build(name="Teardrop", artists=["Massive Attack"], album_name="Mezzanine", album_year=1998)
        ]

    async def test__get_discovery_artists__nominal(
        self,
        openrouter_advisor_live: AdvisorPort,
        taste_profile: TasteProfile,
    ) -> None:
        strategy = await openrouter_advisor_live.get_discovery_artists(
            profile=taste_profile,
            focus=DiscoveryFocus.EXPANSION,
            artists_limit=5,
            locale=Locale.EN,
        )
        assert strategy.strategy_label
        assert len(strategy.artists) > 0

    async def test__pick_discovery_tracks__nominal(
        self,
        openrouter_advisor_live: AdvisorPort,
        discovery_strategy: DiscoveryArtistStrategy,
        discovery_candidates: dict[str, list[Track]],
    ) -> None:
        tracks_picked = await openrouter_advisor_live.pick_discovery_tracks(
            strategy=discovery_strategy,
            candidates=discovery_candidates,
            tracks_limit=3,
            max_tracks_per_artist=2,
        )

        assert len(tracks_picked) > 0

    async def test__pick_exploration_tracks__nominal(
        self,
        openrouter_advisor_live: AdvisorPort,
        exploration_candidates: dict[str, list[Track]],
        liked_tracks: dict[str, list[Track]],
        tracks_kept: list[Track],
    ) -> None:
        picks = await openrouter_advisor_live.pick_exploration_tracks(
            candidates=exploration_candidates,
            liked_tracks=liked_tracks,
            tracks_kept=tracks_kept,
            tracks_limit=3,
            max_tracks_per_artist=2,
        )

        assert len(picks.tracks) > 0
        assert picks.suggested_playlist_name
