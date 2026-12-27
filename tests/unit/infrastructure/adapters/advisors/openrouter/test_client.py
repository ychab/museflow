import json
import logging
from typing import Any

from httpx import codes

import pytest
from pytest_httpx import HTTPXMock

from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.track import Track
from museflow.domain.entities.user import User
from museflow.domain.enums import DiscoveryFocus
from museflow.domain.enums import Locale
from museflow.domain.exceptions import AdvisorRateLimitExceededError
from museflow.domain.exceptions import DiscoveryTasteStrategyError
from museflow.infrastructure.adapters.advisors.openrouter.client import OpenRouterAdvisorAdapter

from tests.unit.factories.entities.taste import TasteEraFactory
from tests.unit.factories.entities.taste import TasteProfileDataFactory
from tests.unit.factories.entities.taste import TasteProfileFactory
from tests.unit.factories.entities.track import TrackFactory
from tests.unit.factories.value_objects.discovery import ArtistSuggestedFactory
from tests.unit.factories.value_objects.discovery import DiscoveryArtistStrategyFactory

URL = "https://openrouter.ai/api/v1/chat/completions"


class TestOpenRouterAdvisorAdapter:
    @pytest.fixture
    def completion(self) -> dict[str, Any]:
        content = {
            "reasoning": "good fit",
            "strategy_label": "Horizon",
            "recommended_artists": [{"name": "Artist X", "sound": "Warm brass", "score": 0.9}],
            "suggested_playlist_name": "My Mix",
        }
        return {
            "model": "google/gemini-2.5-flash",
            "choices": [{"message": {"role": "assistant", "content": json.dumps(content)}, "finish_reason": "stop"}],
        }

    def test__display_name(self, openrouter_advisor: OpenRouterAdvisorAdapter) -> None:
        assert openrouter_advisor.display_name == "OpenRouter"

    async def test__get_discovery_artists__nominal(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        strategy = await openrouter_advisor.get_discovery_artists(
            profile=taste_profile,
            artists_limit=5,
            locale=Locale.FR,
            prompt="lo-fi jazz and soul for focus",
            focus=DiscoveryFocus.EXPANSION,
        )

        assert strategy.strategy_label == "Horizon"
        assert [artist.name for artist in strategy.artists] == ["Artist X"]
        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["model"] == "google/gemini-2.5-flash"
        assert body["response_format"]["json_schema"]["name"] == "DiscoveryArtistsResponse"
        system_message, user_message = body["messages"]
        assert system_message["role"] == "system"
        assert "MuseFlow Navigator" in system_message["content"]
        assert "### FOCUS STRATEGY: expansion" in system_message["content"]
        assert "free text value of the JSON in French" in system_message["content"]
        assert "Except suggested_playlist_name, always in English" in system_message["content"]
        assert user_message == {
            "role": "user",
            "content": "Apply the 'expansion' focus strategy. User request: lo-fi jazz and soul for focus",
        }

    @pytest.mark.parametrize(
        ("prompt", "focus", "expected_message"),
        [
            pytest.param("lo-fi jazz", None, "User request: lo-fi jazz", id="prompt_only"),
            pytest.param(
                None,
                DiscoveryFocus.ROOTS_REVIVAL,
                "Apply the 'roots_revival' focus strategy.",
                id="focus_only",
            ),
            pytest.param(None, None, "Recommend new artists for this user.", id="neither"),
        ],
    )
    async def test__get_discovery_artists__user_message(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
        prompt: str | None,
        focus: DiscoveryFocus | None,
        expected_message: str,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        await openrouter_advisor.get_discovery_artists(
            profile=taste_profile,
            artists_limit=5,
            locale=Locale.EN,
            prompt=prompt,
            focus=focus,
        )

        system_message, user_message = json.loads(httpx_mock.get_requests()[0].content)["messages"]
        assert ("### FOCUS STRATEGY" in system_message["content"]) is (focus is not None)
        # Without a request, the profile leads alone: no rule on what a request settles.
        assert ("### USER REQUEST VS TASTE PROFILE" in system_message["content"]) is (prompt is not None)
        assert ("### ARTISTS NAMED IN THE REQUEST" in system_message["content"]) is (prompt is not None)
        assert user_message["content"] == expected_message

    @pytest.mark.parametrize(
        ("focus", "expected_focus"),
        [
            (DiscoveryFocus.ROOTS_REVIVAL, "technical fingerprint of the oldest era (First Era)."),
            (DiscoveryFocus.CULTURAL_BRIDGE, "at the intersection of First Era and Last Era."),
        ],
    )
    async def test__get_discovery_artists__eras(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
        focus: DiscoveryFocus,
        expected_focus: str,
    ) -> None:
        eras = [
            TasteEraFactory.build(era_label="First Era", started_on="2017-01-15"),
            TasteEraFactory.build(era_label="Last Era", started_on="2025-10-02"),
        ]
        profile = TasteProfileFactory.build(profile=TasteProfileDataFactory.build(taste_timeline=eras))
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        await openrouter_advisor.get_discovery_artists(
            profile=profile,
            artists_limit=5,
            locale=Locale.EN,
            focus=focus,
        )

        system_message = json.loads(httpx_mock.get_requests()[0].content)["messages"][0]
        assert "- Taste Timeline (oldest → newest): First Era → Last Era\n" in system_message["content"]
        assert expected_focus in system_message["content"]

    async def test__get_discovery_artists__with_excluded_artists_builds_exclusion_block(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        await openrouter_advisor.get_discovery_artists(
            profile=taste_profile,
            focus=DiscoveryFocus.EXPANSION,
            artists_limit=5,
            locale=Locale.EN,
            excluded_artists=["Some Artist"],
        )

        system_message = json.loads(httpx_mock.get_requests()[0].content)["messages"][0]["content"]
        assert "### EXCLUSION LIST (DO NOT SUGGEST THESE)\n" in system_message
        assert "- Some Artist" in system_message

    async def test__get_discovery_artists__with_blacklisted_builds_sections(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        await openrouter_advisor.get_discovery_artists(
            profile=taste_profile,
            focus=DiscoveryFocus.EXPANSION,
            artists_limit=5,
            locale=Locale.EN,
            blacklisted_artists=["Taylor Swift"],
            blacklisted_tracks=["Shake It Off by Taylor Swift"],
        )

        body = httpx_mock.get_requests()[0].read().decode()
        assert "PERMANENTLY BLACKLISTED ARTISTS" in body
        assert "Taylor Swift" in body
        assert "PERMANENTLY BLACKLISTED TRACKS" in body
        assert "Shake It Off by Taylor Swift" in body

    async def test__get_discovery_artists__with_liked_tracks_builds_liked_block(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)
        liked: list[Track] = [TrackFactory.build(name="Hey Jude", artists=["The Beatles"])]

        await openrouter_advisor.get_discovery_artists(
            profile=taste_profile,
            focus=DiscoveryFocus.EXPANSION,
            artists_limit=5,
            locale=Locale.EN,
            liked_tracks=liked,
        )

        body = httpx_mock.get_requests()[0].read().decode()
        assert "LIKED TRACKS" in body
        assert "The Beatles" in body
        assert "Hey Jude" in body

    async def test__get_discovery_artists__with_disliked_tracks_builds_disliked_block(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)
        disliked: list[Track] = [TrackFactory.build(name="Plastic Anthem", artists=["The Fictional Band"])]

        await openrouter_advisor.get_discovery_artists(
            profile=taste_profile,
            artists_limit=5,
            locale=Locale.EN,
            disliked_tracks=disliked,
        )

        system_message = json.loads(httpx_mock.get_requests()[0].content)["messages"][0]["content"]
        assert "### DISLIKED TRACKS\n" in system_message
        assert "- The Fictional Band: Plastic Anthem" in system_message

    async def test__get_discovery_artists__with_covered_artists_builds_covered_artists_block(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        await openrouter_advisor.get_discovery_artists(
            profile=taste_profile,
            artists_limit=5,
            locale=Locale.EN,
            covered_artists={"The Fictional Band": 42},
        )

        system_message = json.loads(httpx_mock.get_requests()[0].content)["messages"][0]["content"]
        assert "### ARTISTS ALREADY COVERED IN THE LIBRARY\n" in system_message
        assert "- The Fictional Band (42 tracks)" in system_message

    @pytest.mark.parametrize(
        ("traits", "expected"),
        [
            pytest.param({"openness": 0.3, "adventurousness": 0.3}, "comfort zones", id="comfort_zone"),
            pytest.param({"openness": 0.8, "adventurousness": 0.5}, "adventurous", id="adventurous"),
        ],
    )
    async def test__get_discovery_artists__risk_calibration(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        user: User,
        traits: dict[str, float],
        expected: str,
        completion: dict[str, Any],
        httpx_mock: HTTPXMock,
    ) -> None:
        profile = TasteProfileFactory.build(
            user_id=user.id,
            profile=TasteProfileDataFactory.build(behavioral_traits=traits),
        )
        httpx_mock.add_response(url=URL, method="POST", json=completion)

        await openrouter_advisor.get_discovery_artists(
            profile=profile, focus=DiscoveryFocus.EXPANSION, artists_limit=5, locale=Locale.EN
        )

        assert expected in httpx_mock.get_requests()[0].read().decode()

    async def test__get_discovery_artists__no_choices__raises(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(url=URL, method="POST", json={"choices": []})

        with pytest.raises(DiscoveryTasteStrategyError, match="Invalid discovery strategy response"):
            await openrouter_advisor.get_discovery_artists(
                profile=taste_profile,
                focus=DiscoveryFocus.EXPANSION,
                artists_limit=5,
                locale=Locale.EN,
            )

    async def test__get_discovery_artists__schema_violation__self_heals_then_raises(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={"choices": [{"message": {"content": '{"wrong_key": "oops"}'}, "finish_reason": "stop"}]},
            is_reusable=True,
        )

        with pytest.raises(DiscoveryTasteStrategyError):
            await openrouter_advisor.get_discovery_artists(
                profile=taste_profile,
                focus=DiscoveryFocus.EXPANSION,
                artists_limit=5,
                locale=Locale.EN,
            )

        assert len(httpx_mock.get_requests()) == 3  # initial call + 2 self-healing retries

    async def test__get_discovery_artists__rate_limit__raises(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.TOO_MANY_REQUESTS,
            headers={"Retry-After": "6"},  # above max_retry_wait=5
        )

        with pytest.raises(AdvisorRateLimitExceededError, match="exceeds max wait"):
            await openrouter_advisor.get_discovery_artists(
                profile=taste_profile,
                focus=DiscoveryFocus.EXPANSION,
                artists_limit=5,
                locale=Locale.EN,
            )

    async def test__get_discovery_artists__request_rejected__raises(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        taste_profile: TasteProfile,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            status_code=codes.PAYMENT_REQUIRED,
            json={"error": {"code": 402, "message": "Insufficient credits"}},
        )

        with pytest.raises(DiscoveryTasteStrategyError, match="Insufficient credits"):
            await openrouter_advisor.get_discovery_artists(
                profile=taste_profile,
                focus=DiscoveryFocus.EXPANSION,
                artists_limit=5,
                locale=Locale.EN,
            )

    async def test__pick_discovery_tracks__candidates_listed_by_id(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={
                "choices": [
                    {
                        "message": {"content": '{"picks": [{"id": "2", "score": 0.9, "genre": "rock"}]}'},
                        "finish_reason": "stop",
                    }
                ]
            },
        )
        artist = ArtistSuggestedFactory.build()
        requested = ArtistSuggestedFactory.build(requested=True)
        strategy = DiscoveryArtistStrategyFactory.build(artists=[artist, requested])
        dated = TrackFactory.build(name="Neon Harbor", album_name="Night Drive", album_year=1999)
        undated = TrackFactory.build(name="Glass Rain", album_name=None, album_year=None)
        requested_track = TrackFactory.build(name="Paper Moon", album_name="Late Lights", album_year=2021)

        tracks_picked = await openrouter_advisor.pick_discovery_tracks(
            strategy=strategy,
            candidates={artist.name: [dated, undated], requested.name: [requested_track]},
            tracks_limit=5,
            max_tracks_per_artist=3,
        )

        assert [tp.track for tp in tracks_picked] == [undated]
        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["response_format"]["json_schema"]["name"] == "DiscoveryPicksResponse"
        system_message, user_message = body["messages"]
        assert f"#### {artist.name}\nWanted sound: {artist.sound}\n" in system_message["content"]
        assert "- 1 | Neon Harbor | Night Drive | 1999\n- 2 | Glass Rain | ? | ?" in system_message["content"]
        # The artist whose own tracks the request asks for is marked: no per-artist limit for them.
        assert f"#### {requested.name} (REQUESTED)\nWanted sound: {requested.sound}\n" in system_message["content"]
        assert "- 3 | Paper Moon | Late Lights | 2021" in system_message["content"]
        assert user_message["content"] == "Choose the tracks for this playlist."

    async def test__pick_discovery_tracks__score_below_min__dropped(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        httpx_mock: HTTPXMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A pick scored below 0.7 is one the prompt says to omit: the model returned it anyway."""
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"picks": [{"id": "1", "score": 0.7, "genre": "rock"}, '
                            '{"id": "2", "score": 0.0, "genre": "rock"}]}'
                        },
                        "finish_reason": "stop",
                    }
                ]
            },
        )
        artist = ArtistSuggestedFactory.build()
        kept, omitted = TrackFactory.batch(2)

        with caplog.at_level(logging.INFO):
            tracks_picked = await openrouter_advisor.pick_discovery_tracks(
                strategy=DiscoveryArtistStrategyFactory.build(artists=[artist]),
                candidates={artist.name: [kept, omitted]},
                tracks_limit=5,
                max_tracks_per_artist=3,
            )

        assert [tp.track for tp in tracks_picked] == [kept]
        assert "Picks dropped, scored below 0.7: 1" in caplog.text

    @pytest.mark.parametrize(
        ("prompt", "expected_user_message"),
        [
            pytest.param(None, "Choose the tracks for this playlist.", id="no_prompt"),
            pytest.param("calm and acoustic", "User request: calm and acoustic", id="prompt"),
        ],
    )
    async def test__pick_exploration_tracks__candidates_listed_with_liked_tracks(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        httpx_mock: HTTPXMock,
        prompt: str | None,
        expected_user_message: str,
    ) -> None:
        """No strategy: the artists are the user's favourites, shown with the tracks they rated high."""
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"picks": [{"id": "1", "score": 0.9, "genre": "rock"}],'
                            ' "suggested_playlist_name": "Neon\\u0000Nights"}'
                        },
                        "finish_reason": "stop",
                    }
                ]
            },
        )
        unknown = TrackFactory.build(name="Neon Harbor", album_name="Night Drive", album_year=1999)
        other = TrackFactory.build(name="Glass Rain", album_name="Late Lights", album_year=2021)
        liked = TrackFactory.batch(2, artists=["The Fictional Band"])

        picks = await openrouter_advisor.pick_exploration_tracks(
            candidates={"The Fictional Band": [unknown], "Another Band": [other]},
            liked_tracks={"The Fictional Band": liked},
            tracks_kept=[],
            tracks_limit=5,
            max_tracks_per_artist=3,
            prompt=prompt,
        )

        assert [tp.track for tp in picks.tracks] == [unknown]
        assert picks.suggested_playlist_name == "Neon Nights"
        body = json.loads(httpx_mock.get_requests()[0].content)
        assert body["response_format"]["json_schema"]["name"] == "ExplorationPicksResponse"
        system_message, user_message = body["messages"]
        assert "The artists below are the user's favourites" in system_message["content"]
        assert "### YOUR STRATEGY" not in system_message["content"]
        assert (
            f"#### The Fictional Band\nLiked by the user: {liked[0].name}; {liked[1].name}\n"
            "- 1 | Neon Harbor | Night Drive | 1999"
        ) in system_message["content"]
        assert "#### Another Band\n- 2 | Glass Rain | Late Lights | 2021" in system_message["content"]
        assert "- Pick up to 5 tracks, at most 3 per artist" in system_message["content"]
        # Hits are unknown to the library but likely heard: the picks went to them without this rule.
        assert "hits and best-known singles already" in system_message["content"]
        assert "always in English, without any artist's name" in system_message["content"]
        assert "already in the playlist:" not in system_message["content"]
        assert "### ALREADY IN THE PLAYLIST" not in system_message["content"]
        assert user_message["content"] == expected_user_message

    async def test__pick_exploration_tracks__tracks_kept__listed(
        self,
        openrouter_advisor: OpenRouterAdvisorAdapter,
        httpx_mock: HTTPXMock,
    ) -> None:
        httpx_mock.add_response(
            url=URL,
            method="POST",
            json={"choices": [{"message": {"content": '{"picks": []}'}, "finish_reason": "stop"}]},
        )
        kept = TrackFactory.build(name="Glass Rain", artists=["Another Band"])

        picks = await openrouter_advisor.pick_exploration_tracks(
            candidates={"The Fictional Band": [TrackFactory.build()]},
            liked_tracks={},
            tracks_kept=[kept],
            tracks_limit=5,
            max_tracks_per_artist=3,
        )

        assert picks.tracks == []
        # The picks are paid: a name left out must not refuse them
        assert picks.suggested_playlist_name == ""
        system_message = json.loads(httpx_mock.get_requests()[0].content)["messages"][0]
        assert f"### ALREADY IN THE PLAYLIST\n- {kept}\n" in system_message["content"]
        assert "- Your picks join the tracks already in the playlist:" in system_message["content"]
