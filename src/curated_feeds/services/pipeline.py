from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.config import settings
from curated_feeds.models import Post, Source, SourceStatus
from curated_feeds.services import (
    ai_analyzer,
    content_fetcher,
    deduplicator,
    feed_importer,
    profile_store,
    scorer,
)


def _as_utc_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


async def run_import_for_source(
    session: AsyncSession,
    source: Source,
    reader_profile: str | None = None,
    topics: str | None = None,
) -> tuple[int, int, list[str]]:
    """Returns (imported, skipped, errors)."""
    if reader_profile is None:
        reader_profile = profile_store.read_reader_profile()
    if topics is None:
        topics = profile_store.read_topics()
    imported = 0
    skipped = 0
    errors: list[str] = []
    last_fetched_at = _as_utc_naive(source.last_fetched_at)
    import_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        hours=settings.import_max_age_hours
    )

    try:
        entries = feed_importer.parse_feed(source.url)
    except Exception as exc:
        return 0, 0, [f"Feed parse error for {source.url}: {exc}"]

    for entry in entries:
        if imported >= settings.max_posts_per_import:
            break
        try:
            published_at = _as_utc_naive(entry.published_at)
            if last_fetched_at is not None and published_at is not None and published_at <= last_fetched_at:
                skipped += 1
                continue

            # Too old to ever be visible: skip before any fetch or AI scoring.
            if published_at is not None and published_at < import_cutoff:
                skipped += 1
                continue

            t_hash = deduplicator.title_hash(entry.title)
            if await deduplicator.is_duplicate(session, entry.url, None, t_hash):
                skipped += 1
                continue

            canonical_url, full_text = await content_fetcher.fetch_full_text(entry.url)

            if canonical_url and await deduplicator.is_duplicate(session, entry.url, canonical_url, t_hash):
                skipped += 1
                continue

            content = full_text or entry.content
            analysis = await ai_analyzer.analyze(entry.title, content, reader_profile, topics)

            post_score = float(analysis["post_score"])
            is_visible = source.score >= settings.visibility_threshold

            post = Post(
                source_id=source.id,
                url=entry.url,
                canonical_url=canonical_url,
                title=entry.title,
                content_text=content,
                title_hash=t_hash,
                published_at=published_at,
                tldr=analysis["tldr"],
                keywords=analysis["keywords"],
                post_score=post_score,
                is_visible=is_visible,
            )
            session.add(post)

            await scorer.update_source_score(session, source, post_score)
            imported += 1

        except Exception as exc:
            errors.append(f"Error processing {entry.url}: {exc}")

    source.last_fetched_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.commit()
    return imported, skipped, errors


async def run_full_import(session: AsyncSession) -> dict:
    result = await session.execute(
        select(Source).where(Source.status == SourceStatus.active)
    )
    sources = result.scalars().all()

    reader_profile = profile_store.read_reader_profile()
    topics = profile_store.read_topics()

    total_imported = 0
    total_skipped = 0
    all_errors: list[str] = []

    for source in sources:
        imported, skipped, errors = await run_import_for_source(
            session, source, reader_profile, topics
        )
        total_imported += imported
        total_skipped += skipped
        all_errors.extend(errors)

    return {
        "sources_processed": len(sources),
        "posts_imported": total_imported,
        "posts_skipped": total_skipped,
        "errors": all_errors,
    }
