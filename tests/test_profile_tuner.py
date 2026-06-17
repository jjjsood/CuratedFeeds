import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from curated_feeds.config import settings
from curated_feeds.database import Base
from curated_feeds.models import Feedback, Post, Source, SourceStatus, VoteType
from curated_feeds.services import profile_store, profile_tuner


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


async def _seed_post(session) -> Post:
    source = Source(url="https://ex.com/feed.xml", name="Ex", score=7.0, post_count=1, status=SourceStatus.active)
    session.add(source)
    await session.flush()
    post = Post(
        source_id=source.id,
        url="https://ex.com/a",
        title="Intro to Docker",
        title_hash="h1",
        keywords=["docker", "containers"],
    )
    session.add(post)
    await session.flush()
    return post


def _stub_profiles(monkeypatch):
    written: dict[str, str] = {}
    monkeypatch.setattr(profile_store, "read_reader_profile", lambda: "OLD READER\n")
    monkeypatch.setattr(profile_store, "read_topics", lambda: "OLD TOPICS\n")
    monkeypatch.setattr(profile_store, "write_profile", lambda name, content: written.__setitem__(name, content) or content)
    return written


@pytest.mark.asyncio
async def test_no_comments_is_noop_without_agent_call(session, monkeypatch):
    monkeypatch.setattr(settings, "profile_tuning_enabled", True)
    written = _stub_profiles(monkeypatch)

    async def boom(*_args, **_kwargs):
        raise AssertionError("agent must not be called when no comments pending")

    monkeypatch.setattr(profile_tuner, "_revise_with_agent", boom)

    result = await profile_tuner.tune_profiles(session)

    assert result == {
        "comments_processed": 0,
        "reader_profile_updated": False,
        "topics_updated": False,
        "errors": [],
    }
    assert written == {}


@pytest.mark.asyncio
async def test_disabled_is_noop(session, monkeypatch):
    monkeypatch.setattr(settings, "profile_tuning_enabled", False)
    written = _stub_profiles(monkeypatch)
    post = await _seed_post(session)
    session.add(Feedback(post_id=post.id, vote=VoteType.down, message="too basic"))
    await session.commit()

    result = await profile_tuner.tune_profiles(session)

    assert result["comments_processed"] == 0
    assert written == {}


@pytest.mark.asyncio
async def test_applies_comments_writes_profiles_and_marks_processed(session, monkeypatch):
    monkeypatch.setattr(settings, "profile_tuning_enabled", True)
    written = _stub_profiles(monkeypatch)
    post = await _seed_post(session)

    with_comment = Feedback(post_id=post.id, vote=VoteType.down, message="too beginner-level")
    blank_comment = Feedback(post_id=post.id, vote=VoteType.up, message="   ")
    no_comment = Feedback(post_id=post.id, vote=VoteType.up, message=None)
    session.add_all([with_comment, blank_comment, no_comment])
    await session.commit()

    seen_prompt = {}

    async def fake_agent(reader_profile, topics, pairs):
        seen_prompt["pairs"] = pairs
        seen_prompt["body"] = profile_tuner._build_prompt(reader_profile, topics, pairs)
        return {"reader_profile": "NEW READER", "topics": "NEW TOPICS"}

    monkeypatch.setattr(profile_tuner, "_revise_with_agent", fake_agent)

    result = await profile_tuner.tune_profiles(session)

    assert result["comments_processed"] == 1  # only the real comment
    assert result["reader_profile_updated"] is True
    assert result["topics_updated"] is True
    assert written["reader-profile"] == "NEW READER\n"
    assert written["topics"] == "NEW TOPICS\n"
    # Vote direction and post context reach the agent.
    assert '[DOWN] "too beginner-level"' in seen_prompt["body"]
    assert "Intro to Docker" in seen_prompt["body"]

    await session.refresh(with_comment)
    await session.refresh(blank_comment)
    assert with_comment.processed_at is not None
    assert blank_comment.processed_at is None  # blank never selected

    # A second run finds nothing new.
    second = await profile_tuner.tune_profiles(session)
    assert second["comments_processed"] == 0


@pytest.mark.asyncio
async def test_agent_failure_leaves_comments_unprocessed(session, monkeypatch):
    monkeypatch.setattr(settings, "profile_tuning_enabled", True)
    written = _stub_profiles(monkeypatch)
    post = await _seed_post(session)
    fb = Feedback(post_id=post.id, vote=VoteType.down, message="too basic")
    session.add(fb)
    await session.commit()

    async def failing_agent(*_args, **_kwargs):
        raise RuntimeError("api down")

    monkeypatch.setattr(profile_tuner, "_revise_with_agent", failing_agent)

    result = await profile_tuner.tune_profiles(session)

    assert result["comments_processed"] == 0
    assert result["errors"] == ["Profile tuning failed: api down"]
    assert written == {}

    await session.refresh(fb)
    assert fb.processed_at is None  # retried next run


@pytest.mark.asyncio
async def test_unchanged_doc_not_rewritten(session, monkeypatch):
    monkeypatch.setattr(settings, "profile_tuning_enabled", True)
    written = _stub_profiles(monkeypatch)
    post = await _seed_post(session)
    session.add(Feedback(post_id=post.id, vote=VoteType.up, message="more of this"))
    await session.commit()

    async def fake_agent(*_args, **_kwargs):
        # reader profile identical to current => no write; topics changed => write
        return {"reader_profile": "OLD READER", "topics": "NEW TOPICS"}

    monkeypatch.setattr(profile_tuner, "_revise_with_agent", fake_agent)

    result = await profile_tuner.tune_profiles(session)

    assert result["reader_profile_updated"] is False
    assert result["topics_updated"] is True
    assert "reader-profile" not in written
    assert written["topics"] == "NEW TOPICS\n"
