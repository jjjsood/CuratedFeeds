"""Feedback API tests against a real SQLite session.

Verify that submitting feedback pins the post's post_score: up -> 10.0, down -> 1.0.
"""

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from curated_feeds.api.feedback import submit_feedback
from curated_feeds.database import Base
from curated_feeds.models import Post, Source
from curated_feeds.schemas import FeedbackCreate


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


async def _seed_post(session) -> int:
    source = Source(url="https://example.com/feed.xml", name="Example")
    session.add(source)
    await session.flush()
    post = Post(
        source_id=source.id,
        url="https://example.com/post",
        title="Post",
        title_hash="hash",
        post_score=5.0,
    )
    session.add(post)
    await session.commit()
    return post.id


@pytest.mark.parametrize("vote,expected", [("up", 10.0), ("down", 1.0)])
async def test_feedback_pins_post_score(session, vote, expected):
    post_id = await _seed_post(session)

    feedback = await submit_feedback(post_id, FeedbackCreate(vote=vote), db=session)

    assert feedback.vote.value == vote
    post = await session.get(Post, post_id)
    assert post.post_score == expected


async def test_feedback_missing_post_404(session):
    with pytest.raises(Exception) as exc:
        await submit_feedback(999, FeedbackCreate(vote="up"), db=session)
    assert getattr(exc.value, "status_code", None) == 404
