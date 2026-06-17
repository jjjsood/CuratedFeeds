import pytest
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.mark.asyncio
async def test_analyze_returns_structured_result():
    tool_block = MagicMock()
    tool_block.type = "tool_use"
    tool_block.name = "analyse_post"
    tool_block.input = {
        "tldr": "A summary.",
        "keywords": ["python", "testing"],
        "post_score": 7.5,
    }

    mock_response = MagicMock()
    mock_response.content = [tool_block]

    mock_client = AsyncMock()
    mock_client.messages.create = AsyncMock(return_value=mock_response)

    with patch("curated_feeds.services.ai_analyzer.get_client", return_value=mock_client):
        from curated_feeds.services import ai_analyzer
        result = await ai_analyzer.analyze("Test Title", "Test content")

    assert result["tldr"] == "A summary."
    assert result["keywords"] == ["python", "testing"]
    assert result["post_score"] == 7.5


@pytest.mark.asyncio
async def test_analyze_passes_profile_and_topics_to_model():
    tool_block = MagicMock()
    tool_block.type = "tool_use"
    tool_block.name = "analyse_post"
    tool_block.input = {"tldr": "x", "keywords": [], "post_score": 6.0}
    mock_response = MagicMock()
    mock_response.content = [tool_block]

    mock_client = AsyncMock()
    mock_client.messages.create = AsyncMock(return_value=mock_response)

    with patch("curated_feeds.services.ai_analyzer.get_client", return_value=mock_client):
        from curated_feeds.services import ai_analyzer
        await ai_analyzer.analyze(
            "Title", "content", reader_profile="LOVES_RUST", topics="TOPIC_WASM"
        )

    system = mock_client.messages.create.call_args.kwargs["system"]
    assert "LOVES_RUST" in system
    assert "TOPIC_WASM" in system


@pytest.mark.asyncio
async def test_analyze_falls_back_on_error():
    mock_client = AsyncMock()
    mock_client.messages.create = AsyncMock(side_effect=Exception("API error"))

    with patch("curated_feeds.services.ai_analyzer.get_client", return_value=mock_client):
        from curated_feeds.services import ai_analyzer
        result = await ai_analyzer.analyze("Title", None)

    assert result["tldr"] is None
    assert result["post_score"] == 5.0
