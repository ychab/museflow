from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class PlaylistQualityTotals:
    """What the users think of a set of generated playlists, those deleted after a verdict included."""

    playlists: int = 0
    verdicts: int = 0
    verdicts_up: int = 0
    tracks_count: int = 0  # a track counts once per playlist holding it
    rated_count: int = 0
    rated_sum: int = 0

    @property
    def up_share(self) -> float | None:
        return self.verdicts_up / self.verdicts if self.verdicts else None

    @property
    def rate_avg(self) -> float | None:
        return self.rated_sum / self.rated_count if self.rated_count else None

    @property
    def rated_share(self) -> float | None:
        return self.rated_count / self.tracks_count if self.tracks_count else None


@dataclass(frozen=True, kw_only=True)
class PlaylistQualityGroup:
    # One value per grouping, in the requested order. None when the playlists have no value for a grouping: no focus,
    # or no LLM usage saved to tell the model
    values: list[str | None]
    totals: PlaylistQualityTotals


@dataclass(frozen=True, kw_only=True)
class PlaylistQualitySummary:
    """The quality of the generated playlists per group, and of them all.

    A playlist may count in several groups (one per model), so the total counts it on its own.
    """

    groups: list[PlaylistQualityGroup]
    total: PlaylistQualityTotals
