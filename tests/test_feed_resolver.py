from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from curated_feeds.models import Source, SourceStatus
from curated_feeds.services import discovery, feed_resolver

RSS_WITH_ENTRY = (
    b'<?xml version="1.0"?><rss version="2.0"><channel><title>Blog</title>'
    b"<item><title>Post</title><link>https://site.com/post</link></item>"
    b"</channel></rss>"
)
RSS_EMPTY = b'<?xml version="1.0"?><rss version="2.0"><channel><title>Blog</title></channel></rss>'
HTML_NO_LINK = b"<html><head><title>Blog</title></head><body>hi</body></html>"
HTML_WITH_LINK = (
    b'<html><head><link rel="alternate" type="application/atom+xml" '
    b'href="/feed.atom"></head><body>hi</body></html>'
)


class _FakeResponse:
    def __init__(self, content: bytes, status: int = 200):
        self.content = content
        self.text = content.decode("utf-8", errors="replace")
        self._status = status

    def raise_for_status(self):
        if self._status >= 400:
            raise httpx.HTTPError(f"status {self._status}")


class _FakeClient:
    def __init__(self, pages: dict[str, _FakeResponse]):
        self._pages = pages

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def get(self, url: str):
        response = self._pages.get(url)
        if response is None:
            raise httpx.ConnectError(f"no route to {url}")
        return response


def _patch_pages(monkeypatch, pages: dict[str, bytes]):
    responses = {url: _FakeResponse(content) for url, content in pages.items()}
    monkeypatch.setattr(feed_resolver.httpx, "AsyncClient", lambda **_: _FakeClient(responses))


@pytest.mark.asyncio
async def test_resolve_returns_url_unchanged_when_already_feed(monkeypatch):
    _patch_pages(monkeypatch, {"https://site.com/feed.xml": RSS_WITH_ENTRY})

    result = await feed_resolver.resolve_feed_url("https://site.com/feed.xml")

    assert result == "https://site.com/feed.xml"


@pytest.mark.asyncio
async def test_resolve_uses_link_autodiscovery(monkeypatch):
    _patch_pages(
        monkeypatch,
        {
            "https://site.com/blog": HTML_WITH_LINK,
            "https://site.com/feed.atom": RSS_WITH_ENTRY,
        },
    )

    result = await feed_resolver.resolve_feed_url("https://site.com/blog")

    assert result == "https://site.com/feed.atom"


@pytest.mark.asyncio
async def test_resolve_probes_common_paths(monkeypatch):
    _patch_pages(
        monkeypatch,
        {
            "https://site.com/blog": HTML_NO_LINK,
            "https://site.com/feed.atom": RSS_WITH_ENTRY,
        },
    )

    result = await feed_resolver.resolve_feed_url("https://site.com/blog")

    assert result == "https://site.com/feed.atom"


@pytest.mark.asyncio
async def test_resolve_returns_none_when_no_feed(monkeypatch):
    monkeypatch.setattr(feed_resolver.settings, "feed_resolver_agent_enabled", False)
    _patch_pages(monkeypatch, {"https://site.com/blog": HTML_NO_LINK})

    result = await feed_resolver.resolve_feed_url("https://site.com/blog")

    assert result is None


@pytest.mark.asyncio
async def test_validation_rejects_zero_entry_feed(monkeypatch):
    monkeypatch.setattr(feed_resolver.settings, "feed_resolver_agent_enabled", False)
    _patch_pages(
        monkeypatch,
        {
            "https://site.com/blog": HTML_WITH_LINK,
            "https://site.com/feed.atom": RSS_EMPTY,
        },
    )

    result = await feed_resolver.resolve_feed_url("https://site.com/blog")

    assert result is None


def _new_source_session():
    session = AsyncMock()
    session.add = MagicMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    session.execute.return_value = mock_result
    return session


@pytest.mark.asyncio
async def test_new_source_with_feed_registered_active(monkeypatch):
    session = _new_source_session()
    monkeypatch.setattr(
        discovery.feed_resolver,
        "resolve_feed_url",
        AsyncMock(return_value="https://site.com/feed.xml"),
    )
    candidate = discovery.DiscoveryCandidate(
        url="https://site.com/post",
        title="Post",
        source_url="https://site.com/blog",
    )

    source = await discovery._get_or_create_fetch_source(session, candidate)

    assert source.url == "https://site.com/feed.xml"
    assert source.status == SourceStatus.active


@pytest.mark.asyncio
async def test_new_source_without_feed_registered_paused(monkeypatch):
    session = _new_source_session()
    monkeypatch.setattr(discovery.feed_resolver, "resolve_feed_url", AsyncMock(return_value=None))
    candidate = discovery.DiscoveryCandidate(
        url="https://site.com/post",
        title="Post",
        source_url="https://site.com/blog",
    )

    source = await discovery._get_or_create_fetch_source(session, candidate)

    assert source.url == "https://site.com/blog"
    assert source.status == SourceStatus.paused


@pytest.mark.asyncio
async def test_unresolvable_new_source_keeps_post_and_links_it(monkeypatch):
    from curated_feeds.models import Post

    session = _new_source_session()
    monkeypatch.setattr(
        discovery,
        "collect_discovery_candidates",
        AsyncMock(
            return_value=[
                discovery.DiscoveryCandidate(
                    url="https://site.com/post",
                    title="Good Post",
                    summary="summary",
                    source_url="https://site.com/blog",
                )
            ]
        ),
    )
    monkeypatch.setattr(discovery.feed_resolver, "resolve_feed_url", AsyncMock(return_value=None))
    monkeypatch.setattr(discovery.deduplicator, "is_duplicate", AsyncMock(return_value=False))
    monkeypatch.setattr(
        discovery.content_fetcher, "fetch_full_text", AsyncMock(return_value=(None, "full text"))
    )
    monkeypatch.setattr(
        discovery.ai_analyzer,
        "analyze",
        AsyncMock(
            return_value={"tldr": "x", "keywords": ["k"], "post_score": 8.0}
        ),
    )
    monkeypatch.setattr(discovery.scorer, "update_source_score", AsyncMock())

    result = await discovery.run_discovery_search(session, limit=1)

    assert result["posts_imported"] == 1
    added_source = next(call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], Source))
    added_post = next(call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], Post))
    assert added_source.status == SourceStatus.paused
    assert added_source.url == "https://site.com/blog"
    assert added_post.url == "https://site.com/post"
