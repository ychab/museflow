from museflow.domain.entities.user import User
from museflow.domain.enums import PlaylistQualityGroupBy
from museflow.domain.enums import PlaylistType
from museflow.infrastructure.entrypoints.cli.commands.playlist.quality import playlist_quality_logic

from tests.integration.factories.models.playlist import PlaylistModelFactory


class TestPlaylistQualityLogic:
    async def test__nominal(self, user: User) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.EXPLORE)
        await PlaylistModelFactory.create_async(type=PlaylistType.EXPLORE)

        summary = await playlist_quality_logic(email=user.email, group_by=[PlaylistQualityGroupBy.TYPE])

        assert [group.values for group in summary.groups] == [["explore"]]
        assert summary.total.playlists == 1

    async def test__all_users(self, user: User) -> None:
        await PlaylistModelFactory.create_async(user_id=user.id, type=PlaylistType.EXPLORE)
        await PlaylistModelFactory.create_async(type=PlaylistType.EXPLORE)

        summary = await playlist_quality_logic(email=None, group_by=[PlaylistQualityGroupBy.TYPE])

        assert summary.total.playlists == 2
