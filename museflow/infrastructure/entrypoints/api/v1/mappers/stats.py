from museflow.application.outputs.stats import ArtistRanking
from museflow.application.outputs.stats import TagRanking
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import ArtistRankingResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.stats import TagRankingResponse


def to_artist_ranking_response(ranking: ArtistRanking) -> ArtistRankingResponse:
    return ArtistRankingResponse(
        artist=ranking.stats.artist,
        track_count=ranking.stats.track_count,
        plays_count=ranking.stats.plays_count,
        rated_count=ranking.stats.rated_count,
        rate_avg=ranking.rate_avg,
        quality_score=ranking.quality_score,
        overall_score=ranking.overall_score,
    )


def to_tag_ranking_response(ranking: TagRanking) -> TagRankingResponse:
    return TagRankingResponse(
        tag=ranking.stats.tag,
        track_count=ranking.stats.track_count,
        plays_count=ranking.stats.plays_count,
        rated_count=ranking.stats.rated_count,
        rate_avg=ranking.rate_avg,
        quality_score=ranking.quality_score,
        overall_score=ranking.overall_score,
    )
