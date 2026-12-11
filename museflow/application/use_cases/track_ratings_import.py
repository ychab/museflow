import uuid
from dataclasses import dataclass

from museflow.application.inputs.rate import RatingEntryInput
from museflow.application.mappers.track import to_user_track
from museflow.application.ports.unit_of_work import UnitOfWorkPort


@dataclass(frozen=True, kw_only=True)
class ImportRatingsResult:
    imported_count: int
    rating_skipped_count: int
    created_count: int


async def import_ratings(
    user_id: uuid.UUID,
    entries: list[RatingEntryInput],
    uow: UnitOfWorkPort,
) -> ImportRatingsResult:
    imported_count = 0
    rating_skipped_count = 0

    # Keyed by fingerprint: a track both rated and rating-skipped has two entries, and an upsert takes it once.
    user_tracks = {entry.fingerprint: to_user_track(entry, user_id=user_id) for entry in entries}

    # One block: the import is saved as a whole, or not at all.
    async with uow:
        # Upserted: the library may lack some of them (e.g. a rated discovery never played, after a reset)
        tracks_saved, created_count = await uow.tracks.bulk_upsert(list(user_tracks.values()), batch_size=100)

        for entry in entries:
            user_track_id = tracks_saved[entry.fingerprint].id
            if entry.rating_skipped:
                await uow.tracks.skip_rating(user_id=user_id, user_track_id=user_track_id)
                rating_skipped_count += 1
            elif entry.score is not None:
                await uow.tracks.rate(user_id=user_id, user_track_id=user_track_id, score=entry.score)
                imported_count += 1

    return ImportRatingsResult(
        imported_count=imported_count,
        rating_skipped_count=rating_skipped_count,
        created_count=created_count,
    )
