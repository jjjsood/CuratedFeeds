from math import sqrt

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.config import settings
from curated_feeds.models import Post, Source, SourceStatus


def compute_new_score(
    old_score: float, post_score: float, post_count: int, prior: float | None = None
) -> float:
    # A prior pseudo-count damps how strongly each new observation moves an
    # already-established source score, so scores ramp instead of swinging on a
    # single post. The very first post (post_count=0) is handled separately in
    # update_source_score, where it sets the score outright.
    if prior is None:
        prior = settings.source_score_prior
    weight = 1.0 / (1.0 + sqrt(max(post_count, 0) + max(prior, 0.0)))
    new_score = old_score + weight * (post_score - old_score)
    return max(0.0, min(10.0, new_score))


async def count_active_sources(session: AsyncSession) -> int:
    result = await session.execute(
        select(func.count()).select_from(Source).where(Source.status == SourceStatus.active)
    )
    return int(result.scalar_one())


async def update_source_score(session: AsyncSession, source: Source, post_score: float) -> None:
    was_below_threshold = source.score < settings.visibility_threshold
    if source.post_count == 0:
        # No seed: the first scored post sets the source score outright, so a
        # source is judged on its real content from the start instead of a
        # synthetic starting value. Later posts move it via the damped formula.
        source.score = max(0.0, min(10.0, post_score))
    else:
        source.score = compute_new_score(source.score, post_score, source.post_count)
    source.post_count += 1

    if was_below_threshold and source.score >= settings.visibility_threshold:
        await session.execute(
            update(Post).where(Post.source_id == source.id).values(is_visible=True)
        )

    if source.score <= settings.removal_threshold:
        active_sources = await count_active_sources(session)
        if active_sources <= settings.min_active_sources:
            return
        source.status = SourceStatus.removed
        return

    # Auto-pause sources stuck in the dead zone: enough posts scored to judge
    # them, still below visibility but above removal. Pausing stops wasted
    # fetches while keeping them recoverable (PATCH /sources/{id}).
    if (
        source.status == SourceStatus.active
        and source.post_count >= settings.source_stale_post_count
        and settings.removal_threshold < source.score < settings.visibility_threshold
    ):
        active_sources = await count_active_sources(session)
        if active_sources > settings.min_active_sources:
            source.status = SourceStatus.paused
