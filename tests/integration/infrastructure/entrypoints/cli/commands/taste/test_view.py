from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.taste.view import taste_view_logic

from tests.integration.factories.models.taste import TasteProfileDataFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.unit.factories.entities.taste import TasteEraFactory


class TestTasteViewLogic:
    async def test__nominal(self, user: User) -> None:
        eras = [TasteEraFactory.build(started_on="2021-03-01"), TasteEraFactory.build(started_on="2021-09-01")]
        taste_profile_db = await TasteProfileModelFactory.create_async(
            user_id=user.id, name="my-profile", profile=TasteProfileDataFactory.build(taste_timeline=eras)
        )

        result = await taste_view_logic(email=user.email, name=taste_profile_db.name)

        assert isinstance(result, TasteProfile)
        assert result.name == "my-profile"
        assert [era["started_on"] for era in result.profile["taste_timeline"]] == ["2021-09-01", "2021-03-01"]
