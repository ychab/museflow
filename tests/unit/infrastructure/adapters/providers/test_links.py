import pytest

from museflow.infrastructure.adapters.providers.links import build_playlist_url
from museflow.infrastructure.adapters.providers.links import build_track_url


class TestBuildTrackUrl:
    def test__unknown(self) -> None:
        with pytest.raises(ValueError, match="Unknown provider: FOO"):
            build_track_url(provider="FOO", provider_id="abc")  # type: ignore[arg-type]


class TestBuildPlaylistUrl:
    def test__unknown(self) -> None:
        with pytest.raises(ValueError, match="Unknown provider: FOO"):
            build_playlist_url(provider="FOO", provider_id="abc")  # type: ignore[arg-type]
