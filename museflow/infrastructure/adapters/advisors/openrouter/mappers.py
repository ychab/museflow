from museflow.domain.const import PLAYLIST_TITLE_MAX_LENGTH
from museflow.domain.entities.track import Track
from museflow.domain.utils.text import strip_control_chars
from museflow.domain.value_objects.taste import ArtistSuggested
from museflow.domain.value_objects.taste import DiscoveryArtistStrategy
from museflow.domain.value_objects.taste import TrackPicked
from museflow.infrastructure.adapters.advisors.openrouter.schemas import DiscoveryArtistsResponse
from museflow.infrastructure.adapters.advisors.openrouter.schemas import DiscoveryPicksResponse


def to_discovery_artist_strategy(content: DiscoveryArtistsResponse) -> DiscoveryArtistStrategy:
    return DiscoveryArtistStrategy(
        reasoning=content.reasoning,
        strategy_label=content.strategy_label,
        # Nothing to search when a name holds nothing but control characters.
        artists=[
            ArtistSuggested(
                name=name,
                sound=artist.sound,
                score=_clamp_score(artist.score),
                requested=artist.requested,
            )
            for artist in content.recommended_artists
            if (name := strip_control_chars(artist.name))
        ],
        suggested_playlist_name=clean_suggested_playlist_name(content.suggested_playlist_name),
    )


def to_tracks_picked(content: DiscoveryPicksResponse, candidates: dict[str, Track]) -> list[TrackPicked]:
    """Maps the picked ids back to the candidates: an id the advisor made up, or picked twice, is dropped."""
    tracks_picked: list[TrackPicked] = []
    seen: set[str] = set()
    for pick in content.picks:
        pick_id = pick.id.strip()
        track = candidates.get(pick_id)
        if track is None or pick_id in seen:
            continue

        seen.add(pick_id)
        tracks_picked.append(TrackPicked(track=track, score=_clamp_score(pick.score), genre=pick.genre))

    return tracks_picked


def clean_suggested_playlist_name(name: str) -> str:
    # Cut rather than refused: the reply is paid, and a title is not worth asking for it again
    return strip_control_chars(name)[:PLAYLIST_TITLE_MAX_LENGTH]


def _clamp_score(score: float) -> float:
    return max(0.0, min(1.0, score))
