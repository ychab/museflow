import uuid
from unittest import mock

import pytest

from museflow.application.use_cases.taste_profile_default_set import set_taste_profile_default
from museflow.domain.exceptions import TasteProfileNotFoundError


class TestSetTasteProfileDefaultUseCase:
    async def test__not_found(self, mock_uow: mock.AsyncMock, mock_taste_profile_repository: mock.AsyncMock) -> None:
        mock_taste_profile_repository.set_default.return_value = False

        with pytest.raises(TasteProfileNotFoundError):
            await set_taste_profile_default(user_id=uuid.uuid4(), name="my-profile", uow=mock_uow)
