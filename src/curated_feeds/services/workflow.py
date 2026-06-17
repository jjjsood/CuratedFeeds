from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.config import settings
from curated_feeds.models import Post
from curated_feeds.services.discovery import run_discovery_search
from curated_feeds.services.pipeline import run_full_import
from curated_feeds.services.profile_tuner import tune_profiles


async def count_visible_posts(session: AsyncSession) -> int:
    min_visible_date = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        hours=settings.visible_post_max_age_hours
    )
    post_date = func.coalesce(Post.published_at, Post.created_at)
    result = await session.execute(
        select(func.count())
        .select_from(Post)
        .where(Post.is_visible == True)
        .where(post_date >= min_visible_date)
    )
    return int(result.scalar_one())


async def run_manual_workflow(session: AsyncSession, discovery_limit: int = 10) -> dict:
    # Apply pending feedback comments first so discovery uses fresh profiles.
    try:
        profile_tuning = await tune_profiles(session)
    except Exception as exc:
        profile_tuning = {
            "comments_processed": 0,
            "reader_profile_updated": False,
            "topics_updated": False,
            "errors": [str(exc)],
        }

    feed_import = await run_full_import(session)

    try:
        discovery = await run_discovery_search(
            session,
            limit=max(1, min(discovery_limit, 50)),
        )
    except Exception as exc:
        discovery = {
            "candidates_found": 0,
            "sources_processed": 0,
            "posts_imported": 0,
            "posts_skipped": 0,
            "errors": [str(exc)],
        }

    visible_posts = await count_visible_posts(session)

    return {
        "profile_tuning": profile_tuning,
        "feed_import": feed_import,
        "discovery": discovery,
        "visible_posts": visible_posts,
        "errors": [
            *profile_tuning["errors"],
            *feed_import["errors"],
            *discovery["errors"],
        ],
    }
