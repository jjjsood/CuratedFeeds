from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from curated_feeds.models import Source, SourceStatus
from curated_feeds.services import pipeline
from curated_feeds.services.feed_importer import FeedEntry


@pytest.mark.asyncio
async def test_import_skips_entries_older_than_last_fetch(monkeypatch):
    source = Source(
        id=1,
        url="https://example.com/feed.xml",
        name="Example",
        status=SourceStatus.active,
        last_fetched_at=datetime(2026, 6, 10, 12, 0, 0),
    )
    entry = FeedEntry(
        url="https://example.com/old-post",
        title="Old Post",
        content="Old content",
        published_at=datetime(2026, 6, 10, 11, 0, 0),
    )
    session = AsyncMock()

    monkeypatch.setattr(pipeline.feed_importer, "parse_feed", lambda _url: [entry])
    monkeypatch.setattr(pipeline.deduplicator, "is_duplicate", AsyncMock())
    monkeypatch.setattr(pipeline.content_fetcher, "fetch_full_text", AsyncMock())
    monkeypatch.setattr(pipeline.ai_analyzer, "analyze", AsyncMock())
    monkeypatch.setattr(pipeline.scorer, "update_source_score", AsyncMock())

    imported, skipped, errors = await pipeline.run_import_for_source(session, source)

    assert imported == 0
    assert skipped == 1
    assert errors == []
    pipeline.deduplicator.is_duplicate.assert_not_called()
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_import_skips_entries_older_than_max_age(monkeypatch):
    monkeypatch.setattr(pipeline.settings, "import_max_age_hours", 168)
    source = Source(
        id=1,
        url="https://example.com/feed.xml",
        name="Example",
        status=SourceStatus.active,
        last_fetched_at=None,
    )
    entry = FeedEntry(
        url="https://example.com/ancient-post",
        title="Ancient Post",
        content="Ancient content",
        published_at=datetime(2025, 1, 1, 12, 0, 0),
    )
    session = AsyncMock()

    monkeypatch.setattr(pipeline.feed_importer, "parse_feed", lambda _url: [entry])
    monkeypatch.setattr(pipeline.deduplicator, "is_duplicate", AsyncMock())
    monkeypatch.setattr(pipeline.content_fetcher, "fetch_full_text", AsyncMock())
    monkeypatch.setattr(pipeline.ai_analyzer, "analyze", AsyncMock())
    monkeypatch.setattr(pipeline.scorer, "update_source_score", AsyncMock())

    imported, skipped, errors = await pipeline.run_import_for_source(session, source)

    assert imported == 0
    assert skipped == 1
    assert errors == []
    # Skipped before any network fetch or AI scoring.
    pipeline.content_fetcher.fetch_full_text.assert_not_called()
    pipeline.ai_analyzer.analyze.assert_not_called()
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_import_caps_new_posts_at_max_posts_per_import(monkeypatch):
    monkeypatch.setattr(pipeline.settings, "max_posts_per_import", 3)

    source = Source(
        id=1,
        url="https://example.com/feed.xml",
        name="Example",
        status=SourceStatus.active,
        last_fetched_at=None,
        score=5.0,
    )
    entries = [
        FeedEntry(
            url=f"https://example.com/post-{i}",
            title=f"Post {i}",
            content=f"Content {i}",
            published_at=datetime(2026, 6, 16, 12, 0, 0),
        )
        for i in range(10)
    ]
    session = AsyncMock()

    monkeypatch.setattr(pipeline.feed_importer, "parse_feed", lambda _url: entries)
    monkeypatch.setattr(pipeline.deduplicator, "is_duplicate", AsyncMock(return_value=False))
    monkeypatch.setattr(
        pipeline.content_fetcher,
        "fetch_full_text",
        AsyncMock(return_value=(None, "full text")),
    )
    analyze = AsyncMock(
        return_value={
            "tldr": "tldr",
            "keywords": ["k"],
            "post_score": 7.0,
        }
    )
    monkeypatch.setattr(pipeline.ai_analyzer, "analyze", analyze)
    monkeypatch.setattr(pipeline.scorer, "update_source_score", AsyncMock())

    imported, skipped, errors = await pipeline.run_import_for_source(session, source)

    assert imported == 3
    assert errors == []
    assert analyze.await_count == 3
    assert pipeline.content_fetcher.fetch_full_text.await_count == 3
    assert session.add.call_count == 3
    session.commit.assert_awaited_once()
