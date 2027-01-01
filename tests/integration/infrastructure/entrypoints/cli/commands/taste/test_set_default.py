from museflow.application.ports.repositories.taste import TasteProfileRepository
from museflow.domain.entities.user import User
from museflow.infrastructure.entrypoints.cli.commands.taste.set_default import taste_set_default_logic

from tests.integration.factories.models.taste import TasteProfileModelFactory


class TestTasteSetDefaultLogic:
    async def test__nominal(self, user: User, taste_profile_repository: TasteProfileRepository) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="my-profile")

        await taste_set_default_logic(email=user.email, name="my-profile")

        default_profile = await taste_profile_repository.get_default(user_id=user.id)
        assert default_profile is not None
        assert default_profile.name == "my-profile"
