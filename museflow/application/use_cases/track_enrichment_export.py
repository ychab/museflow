from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.track import Track


async def export_enrichment(uow: UnitOfWorkPort) -> list[Track]:
    async with uow:
        tracks = await uow.tracks.get_catalog()

    # Empty locales still count: the track was enriched as instrumental.
    return [track for track in tracks if track.genres or track.moods or track.locales is not None]
