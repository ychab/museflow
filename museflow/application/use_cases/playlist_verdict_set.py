import uuid

from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.playlist import PlaylistVerdict
from museflow.domain.entities.user import User
from museflow.domain.enums import PlaylistType
from museflow.domain.enums import Verdict
from museflow.domain.enums import VerdictReason
from museflow.domain.exceptions import PlaylistNotFoundError
from museflow.domain.exceptions import PlaylistVerdictNotApplicableError


async def set_playlist_verdict(
    user: User,
    playlist_id: uuid.UUID,
    verdict: Verdict,
    reason: VerdictReason | None,
    uow: UnitOfWorkPort,
) -> None:
    """Saves the user's verdict on a generated playlist, in place of the former one if any.

    Raises:
        PlaylistNotFoundError: If the user has no such playlist.
        PlaylistVerdictNotApplicableError: If it is a history playlist.
    """
    async with uow:
        playlist = await uow.playlists.get(user.id, playlist_id)

        if playlist is None:
            raise PlaylistNotFoundError()
        if playlist.type == PlaylistType.HISTORY:
            raise PlaylistVerdictNotApplicableError()

        # Accepted risk: a playlist its user deletes at this very moment fails the save, as an unexpected error
        run_id = await uow.llm_usage.get_run_id(user_id=user.id, playlist_id=playlist_id)
        await uow.playlists.upsert_verdict(
            PlaylistVerdict(
                user_id=user.id,
                playlist_id=playlist_id,
                verdict=verdict,
                reason=reason,
                type=playlist.type,
                focus=playlist.focus,
                run_id=run_id,
            )
        )
