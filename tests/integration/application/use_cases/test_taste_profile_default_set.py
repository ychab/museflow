import pytest

from museflow.application.ports.repositories.taste import TasteProfileRepository
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.taste_profile_default_set import set_taste_profile_default
from museflow.domain.entities.user import User
from museflow.domain.exceptions import TasteProfileNotFoundError

from tests.integration.factories.models.taste import TasteProfileModelFactory


class TestSetTasteProfileDefaultUseCase:
    async def test__nominal(
        self,
        uow: UnitOfWorkPort,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="summer", is_default=True)
        await TasteProfileModelFactory.create_async(user_id=user.id, name="winter")

        await set_taste_profile_default(user_id=user.id, name="winter", uow=uow)

        profiles = await taste_profile_repository.get_list(user_id=user.id)
        assert {profile.name: profile.is_default for profile in profiles} == {"summer": False, "winter": True}

    async def test__not_found__default_kept(
        self,
        uow: UnitOfWorkPort,
        user: User,
        taste_profile_repository: TasteProfileRepository,
    ) -> None:
        await TasteProfileModelFactory.create_async(user_id=user.id, name="summer", is_default=True)
        await TasteProfileModelFactory.create_async(name="winter")  # Another user

        with pytest.raises(TasteProfileNotFoundError):
            await set_taste_profile_default(user_id=user.id, name="winter", uow=uow)

        default_profile = await taste_profile_repository.get_default(user_id=user.id)
        assert default_profile is not None
        assert default_profile.name == "summer"
