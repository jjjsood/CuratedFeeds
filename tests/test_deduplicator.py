import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from curated_feeds.services.deduplicator import title_hash, is_duplicate


def test_title_hash_normalises_whitespace():
    h1 = title_hash("Hello   World")
    h2 = title_hash("Hello World")
    assert h1 == h2


def test_title_hash_case_insensitive():
    assert title_hash("Python News") == title_hash("PYTHON NEWS")


def test_title_hash_stable():
    assert title_hash("test") == title_hash("test")


@pytest.mark.asyncio
async def test_is_duplicate_by_url():
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = 1
    mock_session.execute.return_value = mock_result

    result = await is_duplicate(mock_session, "https://example.com/post", None, "abc123")
    assert result is True


@pytest.mark.asyncio
async def test_is_not_duplicate():
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_result

    result = await is_duplicate(mock_session, "https://new.com/post", None, "xyz789")
    assert result is False
