from museflow.infrastructure.const import TRACK_NAME_MAX_LENGTH


def is_track_name_too_long(*names: str | None) -> bool:
    return any(name is not None and len(name) > TRACK_NAME_MAX_LENGTH for name in names)
