import uuid

from museflow.application.inputs.enrich import EnrichTracksConfigInput
from museflow.application.ports.unit_of_work import UnitOfWorkPort


async def get_user_ids_to_enrich(uow: UnitOfWorkPort) -> list[uuid.UUID]:
    """The users an enrichment has tracks for: those missing a tag, and that no run holds."""
    async with uow:
        return await uow.tracks.get_user_ids_to_enrich(EnrichTracksConfigInput.fields)
