from datetime import UTC
from datetime import datetime

from museflow.application.inputs.track import ProviderLinkEntryInput
from museflow.application.ports.repositories.llm import LLMUsageRepository
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.use_cases.llm_usage_export import export_llm_usage
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider

from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.unit.factories.entities.llm import LLMUsageRecordFactory


class TestExportLLMUsageUseCase:
    async def test__nominal(self, user: User, uow: UnitOfWorkPort, llm_usage_repository: LLMUsageRepository) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="my-profile")
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id, provider_id="playlist-id")
        with_links = LLMUsageRecordFactory.build(
            user_id=user.id,
            profile_id=profile_db.id,
            playlist_id=playlist_db.id,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        without_links = LLMUsageRecordFactory.build(user_id=user.id, created_at=datetime(2026, 2, 1, tzinfo=UTC))
        await llm_usage_repository.bulk_create([without_links, with_links])

        entries = await export_llm_usage(user_id=user.id, uow=uow)

        assert [entry.profile_name for entry in entries] == ["my-profile", None]
        assert [entry.playlist_link for entry in entries] == [
            ProviderLinkEntryInput(provider=MusicProvider.SPOTIFY, provider_id="playlist-id"),
            None,
        ]
        entry = entries[0]
        assert (entry.run_id, entry.operation, entry.created_at) == (
            with_links.run_id,
            with_links.operation,
            with_links.created_at,
        )
        assert (entry.step, entry.model, entry.reasoning_effort, entry.calls, entry.cost, entry.duration) == (
            with_links.usage.step,
            with_links.usage.model,
            with_links.usage.reasoning_effort,
            with_links.usage.calls,
            with_links.usage.cost,
            with_links.usage.duration,
        )
