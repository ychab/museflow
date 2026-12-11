import uuid
from dataclasses import dataclass

from museflow.application.inputs.llm import LLMUsageEntryInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.llm import LLMUsageRecord
from museflow.domain.enums import LLMOperation
from museflow.domain.value_objects.llm import LLMUsage


@dataclass(frozen=True, kw_only=True)
class ImportLLMUsageResult:
    imported_count: int
    skipped_count: int


async def import_llm_usage(
    user_id: uuid.UUID | None,
    entries: list[LLMUsageEntryInput],
    uow: UnitOfWorkPort,
) -> ImportLLMUsageResult:
    """Imports what the user paid, or the service when None: its rows have no profile nor playlist.

    Raises:
        ValueError: If the service is given a run it never pays: most likely the file of a user, in the same format.
    """
    if user_id is None and any(entry.operation != LLMOperation.ENRICH for entry in entries):
        raise ValueError("The service only pays the enrichment: this file holds the usage of a user")

    # One block: the import is saved as a whole, or not at all.
    async with uow:
        profiles = await uow.taste_profiles.get_list(user_id=user_id) if user_id else []
        playlists = await uow.playlists.get_list(user_id=user_id) if user_id else []

        profile_ids = {profile.name: profile.id for profile in profiles}
        playlist_ids = {(playlist.provider, playlist.provider_id): playlist.id for playlist in playlists}

        records = [
            LLMUsageRecord(
                user_id=user_id,
                run_id=entry.run_id,
                operation=entry.operation,
                usage=LLMUsage(
                    step=entry.step,
                    model=entry.model,
                    reasoning_effort=entry.reasoning_effort,
                    calls=entry.calls,
                    prompt_tokens=entry.prompt_tokens,
                    completion_tokens=entry.completion_tokens,
                    reasoning_tokens=entry.reasoning_tokens,
                    cost=entry.cost,
                    duration=entry.duration,
                ),
                # A link survives when its profile or its playlist was imported first.
                profile_id=profile_ids.get(entry.profile_name) if entry.profile_name else None,
                playlist_id=(
                    playlist_ids.get((entry.playlist_link.provider, entry.playlist_link.provider_id))
                    if entry.playlist_link
                    else None
                ),
                created_at=entry.created_at,
            )
            for entry in entries
        ]

        # A run has one row per step and model: a row already there is skipped, so importing twice adds nothing.
        imported_count = await uow.llm_usage.bulk_create(records) if records else 0

    return ImportLLMUsageResult(imported_count=imported_count, skipped_count=len(entries) - imported_count)
