from unittest import mock

import pytest

from museflow.application.use_cases.llm_usage_import import import_llm_usage
from museflow.domain.enums import LLMOperation

from tests.unit.factories.inputs.llm import LLMUsageEntryInputFactory


class TestImportLLMUsageUseCase:
    async def test__service__user_file__refused(
        self,
        mock_uow: mock.AsyncMock,
        mock_llm_usage_repository: mock.AsyncMock,
    ) -> None:
        # A user's file may hold their past enrichments too
        entries = [
            LLMUsageEntryInputFactory.build(operation=LLMOperation.ENRICH),
            LLMUsageEntryInputFactory.build(operation=LLMOperation.DISCOVER),
        ]

        with pytest.raises(ValueError, match="this file holds the usage of a user"):
            await import_llm_usage(user_id=None, entries=entries, uow=mock_uow)

        mock_llm_usage_repository.bulk_create.assert_not_awaited()
