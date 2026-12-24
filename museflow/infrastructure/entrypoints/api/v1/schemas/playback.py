import uuid

from pydantic import BaseModel


class PlaybackPlayRequest(BaseModel):
    track_id: uuid.UUID
