from abc import ABC
from abc import abstractmethod

from museflow.application.outputs.track import TracksFound
from museflow.domain.entities.playlist import Playlist
from museflow.domain.entities.track import Track
from museflow.domain.enums import MusicProvider
from museflow.domain.enums import PlaylistType


class ProviderLibraryPort(ABC):
    """The catalogue search, the playlists and the playback of the user's account on a music provider."""

    @property
    @abstractmethod
    def provider(self) -> MusicProvider:
        """The provider whose IDs the tracks and the covers found carry."""
        ...

    @abstractmethod
    async def search_artist_tracks(
        self,
        artist: str,
        max_pages: int,
        page_size: int = 10,
    ) -> TracksFound:
        """Retrieves tracks of an artist, in the provider's relevance order, over at most `max_pages` pages.

        The provider may also return tracks of artists with a close name: the caller checks the candidates.

        Raises:
            ProviderSearchQueryInvalidError: If the provider rejects the query as malformed.
        """
        ...

    @abstractmethod
    async def search_artist_catalogue(self, artist: str, max_pages: int) -> TracksFound:
        """Retrieves as much of an artist's catalogue as the provider's search reaches, `max_pages` per query.

        Deeper than `search_artist_tracks`, whose first results are the artist's best-known tracks, and costlier: the
        provider may run several queries. For an artist whose own tracks the user asks for. The provider may also
        return tracks of artists with a close name: the caller checks the candidates.

        Raises:
            ProviderSearchQueryInvalidError: If the provider rejects the query as malformed.
        """
        ...

    @abstractmethod
    async def create_playlist(
        self,
        title: str,
        type: PlaylistType,
        tracks: list[Track],
        is_public: bool = False,
    ) -> Playlist:
        """Creates the playlist on the user's account, with the tracks in their order.

        The provider may add a mark of ours to its name there: the playlist returned keeps the title as given.

        The playlist returned holds no track: the caller sets them, as its user has them.
        """
        ...

    @abstractmethod
    async def delete_playlist(self, provider_playlist_id: str) -> None:
        """Remove a playlist from the user's provider library."""
        ...

    @abstractmethod
    async def play_track(self, track_provider_id: str, position_ms: int) -> None:
        """Start playing a track immediately on the user's active provider device.

        Raises:
            ProviderNoActiveDeviceError: If no device is currently active.
            ProviderPremiumRequiredError: If the user's account doesn't support playback control.
            ProviderPlaybackRefusedError: If the provider refuses the command for another reason.
        """
        ...

    @abstractmethod
    async def pause_playback(self) -> None:
        """Pause the user's active provider device, whatever it plays; already paused, it stays so.

        Raises:
            ProviderNoActiveDeviceError: If no device is currently active.
            ProviderPremiumRequiredError: If the user's account doesn't support playback control.
            ProviderPlaybackRefusedError: If the provider refuses the command for another reason.
        """
        ...
