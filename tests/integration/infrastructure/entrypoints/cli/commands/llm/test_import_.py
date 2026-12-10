from museflow.application.ports.repositories.llm import LLMUsageRepository
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMOperation
from museflow.infrastructure.entrypoints.cli.commands.llm.export import llm_export_logic
from museflow.infrastructure.entrypoints.cli.commands.llm.import_ import llm_import_logic

from tests.integration.factories.models.user import UserModelFactory
from tests.unit.factories.entities.llm import LLMUsageRecordFactory


class TestLlmImportLogic:
    async def test__nominal(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        source_user_db = await UserModelFactory.create_async()
        # An explore run, whose operation is the newest value of the database enum.
        records = LLMUsageRecordFactory.batch(2, user_id=source_user_db.id, operation=LLMOperation.EXPLORE)
        await llm_usage_repository.bulk_create(records)
        # The data as the YAML file holds it: Decimal, timedelta and datetime as strings.
        data = [entry.model_dump(mode="json") for entry in await llm_export_logic(email=source_user_db.email)]

        result = await llm_import_logic(email=user.email, data=data)

        assert (result.imported_count, result.skipped_count) == (2, 0)
        imported = await llm_usage_repository.get_list(user_id=user.id)
        assert sorted((record.run_id, record.operation, record.usage) for record in imported) == sorted(
            (record.run_id, record.operation, record.usage) for record in records
        )

    async def test__service(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        record = LLMUsageRecordFactory.build(user_id=user.id, operation=LLMOperation.ENRICH)
        await llm_usage_repository.bulk_create([record])
        data = [entry.model_dump(mode="json") for entry in await llm_export_logic(email=user.email)]

        result = await llm_import_logic(email=None, data=data)

        assert (result.imported_count, result.skipped_count) == (1, 0)
        [imported] = await llm_usage_repository.get_list(user_id=None)
        assert (imported.run_id, imported.operation, imported.usage) == (record.run_id, record.operation, record.usage)
