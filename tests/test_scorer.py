import pytest
from math import sqrt
from unittest.mock import AsyncMock, MagicMock

from curated_feeds.config import settings
from curated_feeds.models import Source, SourceStatus
from curated_feeds.services.scorer import compute_new_score, update_source_score


def test_first_post_is_damped_by_prior():
    # post_count=0 with default prior=1 → weight=0.5, seed is not fully overwritten
    score = compute_new_score(5.0, 9.0, 0)
    assert score == pytest.approx(7.0)


def test_prior_zero_reproduces_full_first_post_jump():
    # Opting out of the prior restores the old behaviour (weight 1.0).
    score = compute_new_score(5.0, 9.0, 0, prior=0.0)
    assert score == pytest.approx(9.0)


def test_established_source_moves_slowly():
    prior = settings.source_score_prior
    weight = 1.0 / (1.0 + sqrt(100 + prior))
    expected = 5.0 + weight * (1.0 - 5.0)
    score = compute_new_score(5.0, 1.0, 100)
    assert score == pytest.approx(expected)


def test_score_clamped_at_zero():
    score = compute_new_score(0.5, 0.0, 0)
    assert score >= 0.0


def test_score_clamped_at_ten():
    score = compute_new_score(9.5, 10.0, 0)
    assert score <= 10.0


def test_single_bad_post_doesnt_tank_established_source():
    score = compute_new_score(8.0, 0.0, 200)
    assert score > 7.0


@pytest.mark.asyncio
async def test_first_post_sets_source_score_without_seed():
    # No seed: a brand-new source (score 0.0, post_count 0) takes its first
    # post score outright instead of being damped toward a seed value.
    source = Source(
        url="https://example.com/feed.xml",
        name="Example",
        score=0.0,
        post_count=0,
        status=SourceStatus.active,
    )
    session = AsyncMock()

    await update_source_score(session, source, 8.0)

    assert source.score == pytest.approx(8.0)
    assert source.post_count == 1


@pytest.mark.asyncio
async def test_weak_first_post_leaves_source_below_visibility():
    # A weak first post keeps the source below the visibility threshold, so its
    # posts are not retroactively made visible.
    source = Source(
        url="https://example.com/feed.xml",
        name="Example",
        score=0.0,
        post_count=0,
        status=SourceStatus.active,
    )
    session = AsyncMock()

    await update_source_score(session, source, 4.0)

    assert source.score == pytest.approx(4.0)
    session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_source_below_removal_threshold_stays_active_at_minimum(monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    source = Source(
        url="https://example.com/feed.xml",
        name="Example",
        score=2.5,
        post_count=0,
        status=SourceStatus.active,
    )
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one.return_value = 5
    mock_session.execute.return_value = mock_result

    await update_source_score(mock_session, source, 1.0)

    assert source.status == SourceStatus.active


@pytest.mark.asyncio
async def test_source_below_removal_threshold_is_removed_above_minimum(monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    source = Source(
        url="https://example.com/feed.xml",
        name="Example",
        score=2.5,
        post_count=0,
        status=SourceStatus.active,
    )
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one.return_value = 6
    mock_session.execute.return_value = mock_result

    await update_source_score(mock_session, source, 1.0)

    assert source.status == SourceStatus.removed


@pytest.mark.asyncio
async def test_stale_dead_zone_source_is_paused(monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    monkeypatch.setattr(settings, "source_stale_post_count", 5)
    # score stays ~5: below visibility (6.0), above removal (3.0).
    source = Source(
        url="https://example.com/feed.xml",
        name="Example",
        score=5.0,
        post_count=5,
        status=SourceStatus.active,
    )
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one.return_value = 8
    mock_session.execute.return_value = mock_result

    await update_source_score(mock_session, source, 5.0)

    assert source.status == SourceStatus.paused


@pytest.mark.asyncio
async def test_stale_dead_zone_source_protected_at_minimum(monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    monkeypatch.setattr(settings, "source_stale_post_count", 5)
    source = Source(
        url="https://example.com/feed.xml",
        name="Example",
        score=5.0,
        post_count=5,
        status=SourceStatus.active,
    )
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one.return_value = 5
    mock_session.execute.return_value = mock_result

    await update_source_score(mock_session, source, 5.0)

    assert source.status == SourceStatus.active


@pytest.mark.asyncio
async def test_dead_zone_source_not_paused_before_stale_count(monkeypatch):
    monkeypatch.setattr(settings, "min_active_sources", 5)
    monkeypatch.setattr(settings, "source_stale_post_count", 5)
    source = Source(
        url="https://example.com/feed.xml",
        name="Example",
        score=5.0,
        post_count=2,
        status=SourceStatus.active,
    )
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one.return_value = 8
    mock_session.execute.return_value = mock_result

    await update_source_score(mock_session, source, 5.0)

    assert source.status == SourceStatus.active
