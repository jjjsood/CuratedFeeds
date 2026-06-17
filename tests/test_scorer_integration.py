"""Integration tests for removal logic against a real SQLite session.

Unlike test_scorer.py (which mocks the session), these exercise the real
count_active_sources SQL query and verify the removed status is persisted.
"""

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from curated_feeds.config import settings
from curated_feeds.database import Base
from curated_feeds.models import Source, SourceStatus
from curated_feeds.services import scorer


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


async def _seed_active_sources(session, count: int) -> None:
    for i in range(count):
        session.add(
            Source(
                url=f"https://good{i}.example.com/feed.xml",
                name=f"Good {i}",
                score=8.0,
                post_count=10,
                status=SourceStatus.active,
            )
        )
    await session.commit()


@pytest.mark.asyncio
async def test_bad_source_removed_above_minimum(session, monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    monkeypatch.setattr(settings, "removal_threshold", 3.0)

    # 6 good sources + 1 bad one => 7 active, above the minimum of 5.
    await _seed_active_sources(session, 6)
    bad = Source(
        url="https://bad.example.com/feed.xml",
        name="Bad Source",
        score=3.5,
        post_count=0,
        status=SourceStatus.active,
    )
    session.add(bad)
    await session.commit()

    # post_count=0 => weight 1.0 => score jumps to the bad post score (1.0).
    await scorer.update_source_score(session, bad, post_score=1.0)
    await session.commit()

    refreshed = await session.get(Source, bad.id)
    assert refreshed.score <= settings.removal_threshold
    assert refreshed.status == SourceStatus.removed

    active = await scorer.count_active_sources(session)
    assert active == 6  # bad one dropped out


@pytest.mark.asyncio
async def test_bad_source_protected_at_minimum(session, monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    monkeypatch.setattr(settings, "removal_threshold", 3.0)

    # 4 good + 1 bad => exactly 5 active, at the minimum floor.
    await _seed_active_sources(session, 4)
    bad = Source(
        url="https://bad.example.com/feed.xml",
        name="Bad Source",
        score=3.5,
        post_count=0,
        status=SourceStatus.active,
    )
    session.add(bad)
    await session.commit()

    await scorer.update_source_score(session, bad, post_score=1.0)
    await session.commit()

    refreshed = await session.get(Source, bad.id)
    assert refreshed.score <= settings.removal_threshold
    assert refreshed.status == SourceStatus.active  # protected by the floor

    active = await scorer.count_active_sources(session)
    assert active == 5


@pytest.mark.asyncio
async def test_repeated_bad_posts_eventually_remove_established_source(session, monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    monkeypatch.setattr(settings, "removal_threshold", 3.0)

    await _seed_active_sources(session, 6)
    bad = Source(
        url="https://decline.example.com/feed.xml",
        name="Declining Source",
        score=8.0,
        post_count=5,
        status=SourceStatus.active,
    )
    session.add(bad)
    await session.commit()

    # A healthy source does not die from one bad post; it erodes over many.
    posts_needed = 0
    for _ in range(100):
        await scorer.update_source_score(session, bad, post_score=0.5)
        posts_needed += 1
        if bad.status == SourceStatus.removed:
            break
    await session.commit()

    refreshed = await session.get(Source, bad.id)
    assert refreshed.status == SourceStatus.removed
    assert posts_needed > 1  # erosion, not instant death
