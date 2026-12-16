import uuid

import pytest

from museflow.domain.entities.playlist import PlaylistVerdict
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.domain.enums import VerdictReason


class TestPlaylistVerdict:
    def test__reason__verdict_up(self) -> None:
        with pytest.raises(ValueError, match="Only a verdict down takes a reason"):
            PlaylistVerdict(
                user_id=uuid.uuid4(),
                playlist_id=uuid.uuid4(),
                verdict=Verdict.UP,
                reason=VerdictReason.OFF_TOPIC,
                type=PlaylistType.DISCOVERY,
            )
