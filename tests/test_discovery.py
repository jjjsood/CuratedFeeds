import json
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from curated_feeds.models import Post, Source, SourceStatus
from curated_feeds.services import discovery


def test_parse_search_output_accepts_json_with_noise():
    output = """
    Here is the JSON:
    {"candidates":[{"url":"https://example.com/post","title":"Deep Dive","source_url":"https://example.com"}]}
    """

    candidates = discovery.parse_search_output(output)

    assert len(candidates) == 1
    assert candidates[0].url == "https://example.com/post"
    assert candidates[0].title == "Deep Dive"


def test_parse_search_output_filters_invalid_candidates():
    output = """
    {"candidates":[
      {"url":"https://example.com/post","title":"Valid"},
      {"url":"mailto:test@example.com","title":"Invalid"},
      {"url":"https://example.com/no-title","title":""},
      {"url":"https://example.com/post","title":"Duplicate"}
    ]}
    """

    candidates = discovery.parse_search_output(output)

    assert [candidate.url for candidate in candidates] == ["https://example.com/post"]


def test_parse_search_output_accepts_claude_structured_output():
    output = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "structured_output": {
                "candidates": [
                    {
                        "url": "https://example.com/post",
                        "title": "Deep Dive",
                        "summary": "Relevant engineering writeup",
                        "published_at": "2026-06-10T12:30:00Z",
                    }
                ]
            },
        }
    )

    candidates = discovery.parse_search_output(output)

    assert len(candidates) == 1
    assert candidates[0].url == "https://example.com/post"
    assert candidates[0].published_at.year == 2026


def test_build_search_prompt_invokes_project_skill():
    prompt = discovery.build_search_prompt("reader", "topics", 3)

    assert prompt.startswith("/curated-feed-discovery")
    assert "Reader profile:\nreader" in prompt
    assert "Search topics:\ntopics" in prompt
    assert "Limit: 3" in prompt
    assert "Exclude" not in prompt


def test_build_search_prompt_includes_exclude_block():
    prompt = discovery.build_search_prompt("reader", "topics", 3, ["example.com", "foo.io"])

    assert "Exclude" in prompt
    assert "example.com, foo.io" in prompt


@pytest.mark.asyncio
async def test_fetch_known_domains_extracts_and_normalizes_hosts():
    session = AsyncMock()
    sources = MagicMock()
    sources.all.return_value = [("https://www.Example.com/feed.xml",)]
    posts = MagicMock()
    posts.all.return_value = [("https://example.com/post",), ("http://Other.io/a",)]
    canonicals = MagicMock()
    canonicals.all.return_value = [(None,)]
    session.execute = AsyncMock(side_effect=[sources, posts, canonicals])

    domains = await discovery.fetch_known_domains(session)

    assert domains == ["example.com", "other.io"]


@pytest.mark.asyncio
async def test_process_discovery_cache_skips_known_domains(monkeypatch):
    session = AsyncMock()
    session.add = MagicMock()
    monkeypatch.setattr(discovery.deduplicator, "is_duplicate", AsyncMock(return_value=False))
    analyze_mock = AsyncMock(return_value={"tldr": "x", "keywords": [], "post_score": 9.0})
    monkeypatch.setattr(discovery.ai_analyzer, "analyze", analyze_mock)
    fetch_mock = AsyncMock(return_value=(None, "text"))
    monkeypatch.setattr(discovery.content_fetcher, "fetch_full_text", fetch_mock)

    candidates = [discovery.DiscoveryCandidate(url="https://known.com/a", title="A")]
    imported, skipped, errors, processed = await discovery._process_discovery_cache(
        session, candidates, "reader", "topics", {"known.com"}
    )

    assert imported == 0
    assert skipped == 1
    analyze_mock.assert_not_called()
    fetch_mock.assert_not_called()


class _FakeClaudeProcess:
    def __init__(self, stdout: str, stderr: str = "", returncode: int = 0):
        self._stdout = stdout.encode()
        self._stderr = stderr.encode()
        self.returncode = returncode

    async def communicate(self):
        return self._stdout, self._stderr

    def kill(self):
        return None

    async def wait(self):
        return self.returncode


@pytest.mark.asyncio
async def test_search_with_claude_logs_audit_summary_without_raw_output(monkeypatch, caplog):
    output = json.dumps(
        {
            "structured_output": {
                "candidates": [
                    {"url": "https://example.com/post", "title": "Deep Dive"},
                ]
            }
        }
    )

    async def fake_subprocess_exec(*args, **kwargs):
        return _FakeClaudeProcess(output)

    monkeypatch.setattr(discovery.asyncio, "create_subprocess_exec", fake_subprocess_exec)
    monkeypatch.setattr(discovery.settings, "discovery_audit_log_raw", False)
    monkeypatch.setattr(discovery.settings, "discovery_audit_log_candidate_urls", True)

    with caplog.at_level(logging.INFO, logger=discovery.logger.name):
        candidates = await discovery.search_with_claude("reader secret", "topics secret", 1)

    assert [candidate.url for candidate in candidates] == ["https://example.com/post"]
    messages = [record.getMessage() for record in caplog.records]
    assert any("Claude discovery started" in message for message in messages)
    assert any("Claude discovery completed" in message for message in messages)
    assert any("https://example.com/post" in message for message in messages)
    assert all("reader secret" not in message for message in messages)
    assert all("topics secret" not in message for message in messages)
    assert all(output not in message for message in messages)


@pytest.mark.asyncio
async def test_search_with_claude_can_log_raw_output_when_enabled(monkeypatch, caplog):
    output = json.dumps({"structured_output": {"candidates": []}})

    async def fake_subprocess_exec(*args, **kwargs):
        return _FakeClaudeProcess(output, stderr="diagnostic")

    monkeypatch.setattr(discovery.asyncio, "create_subprocess_exec", fake_subprocess_exec)
    monkeypatch.setattr(discovery.settings, "discovery_audit_log_raw", True)
    monkeypatch.setattr(discovery.settings, "discovery_audit_log_max_chars", 20000)

    with caplog.at_level(logging.DEBUG, logger=discovery.logger.name):
        await discovery.search_with_claude("reader", "topics", 1)

    messages = [record.getMessage() for record in caplog.records]
    assert any("Claude discovery raw stdout" in message and output in message for message in messages)
    assert any("Claude discovery raw stderr" in message and "diagnostic" in message for message in messages)


@pytest.mark.asyncio
async def test_search_with_claude_retries_transient_failure(monkeypatch, caplog):
    output = json.dumps(
        {"structured_output": {"candidates": [{"url": "https://example.com/post", "title": "Deep Dive"}]}}
    )
    processes = [
        _FakeClaudeProcess("", stderr="", returncode=1),
        _FakeClaudeProcess(output),
    ]
    calls = {"n": 0}

    async def fake_subprocess_exec(*args, **kwargs):
        proc = processes[calls["n"]]
        calls["n"] += 1
        return proc

    monkeypatch.setattr(discovery.asyncio, "create_subprocess_exec", fake_subprocess_exec)
    monkeypatch.setattr(discovery.settings, "discovery_max_attempts", 3)
    monkeypatch.setattr(discovery.settings, "discovery_retry_backoff_seconds", 0.0)
    monkeypatch.setattr(discovery.asyncio, "sleep", AsyncMock())

    with caplog.at_level(logging.WARNING, logger=discovery.logger.name):
        candidates = await discovery.search_with_claude("reader", "topics", 1)

    assert [candidate.url for candidate in candidates] == ["https://example.com/post"]
    assert calls["n"] == 2
    assert any("Claude discovery retrying" in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
async def test_search_with_claude_raises_after_exhausting_retries(monkeypatch):
    calls = {"n": 0}

    async def fake_subprocess_exec(*args, **kwargs):
        calls["n"] += 1
        return _FakeClaudeProcess("", stderr="boom", returncode=1)

    monkeypatch.setattr(discovery.asyncio, "create_subprocess_exec", fake_subprocess_exec)
    monkeypatch.setattr(discovery.settings, "discovery_max_attempts", 2)
    monkeypatch.setattr(discovery.settings, "discovery_retry_backoff_seconds", 0.0)
    monkeypatch.setattr(discovery.asyncio, "sleep", AsyncMock())

    with pytest.raises(RuntimeError, match="Claude search failed"):
        await discovery.search_with_claude("reader", "topics", 1)

    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_search_with_claude_does_not_retry_timeout_by_default(monkeypatch):
    calls = {"n": 0}

    async def fake_subprocess_exec(*args, **kwargs):
        calls["n"] += 1
        return _FakeClaudeProcess("", returncode=0)

    async def fake_wait_for(coro, timeout):
        coro.close()
        raise TimeoutError

    monkeypatch.setattr(discovery.asyncio, "create_subprocess_exec", fake_subprocess_exec)
    monkeypatch.setattr(discovery.asyncio, "wait_for", fake_wait_for)
    monkeypatch.setattr(discovery.settings, "discovery_max_attempts", 3)
    monkeypatch.setattr(discovery.settings, "discovery_retry_on_timeout", False)

    with pytest.raises(discovery.DiscoveryTimeoutError):
        await discovery.search_with_claude("reader", "topics", 1)

    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_run_discovery_search_persists_only_scored_visible_candidates(monkeypatch):
    session = AsyncMock()
    session.add = MagicMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    session.execute.return_value = mock_result

    monkeypatch.setattr(discovery, "fetch_known_domains", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        discovery,
        "collect_discovery_candidates",
        AsyncMock(
            return_value=[
                discovery.DiscoveryCandidate(
                    url="https://example.com/post",
                    title="Good Post",
                    summary="Good summary",
                    feed_url="https://example.com/feed.xml",
                    source_name="Example",
                ),
                discovery.DiscoveryCandidate(
                    url="https://example.com/weak",
                    title="Weak Post",
                    summary="Weak summary",
                    feed_url="https://weak.example/feed.xml",
                )
            ]
        ),
    )
    monkeypatch.setattr(
        discovery.feed_resolver,
        "resolve_feed_url",
        AsyncMock(side_effect=lambda url: url),
    )
    monkeypatch.setattr(discovery.deduplicator, "is_duplicate", AsyncMock(return_value=False))
    monkeypatch.setattr(
        discovery.content_fetcher,
        "fetch_full_text",
        AsyncMock(side_effect=[(None, "Good full text"), (None, "Weak full text")]),
    )
    monkeypatch.setattr(
        discovery.ai_analyzer,
        "analyze",
        AsyncMock(
            side_effect=[
                {"tldr": "Good", "keywords": ["good"], "post_score": 8.0},
                {"tldr": "Weak", "keywords": ["weak"], "post_score": 5.0},
            ]
        ),
    )

    result = await discovery.run_discovery_search(session, limit=2)

    assert result["candidates_found"] == 2
    assert result["posts_imported"] == 1
    assert result["posts_skipped"] == 1
    assert result["sources_processed"] == 1
    session.commit.assert_awaited_once()

    added_source = next(call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], Source))
    added_post = next(call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], Post))
    assert added_source.url == "https://example.com/feed.xml"
    assert added_source.status == SourceStatus.active
    assert added_post.url == "https://example.com/post"
    assert added_post.is_visible is True
