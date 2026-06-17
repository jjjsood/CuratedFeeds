from time import struct_time
from unittest.mock import MagicMock

from curated_feeds.services import feed_importer


def test_parse_feed_reads_published_at(monkeypatch):
    entry = {
        "link": "https://example.com/post",
        "title": "Example Post",
        "summary": "Summary",
        "published_parsed": struct_time((2026, 6, 10, 12, 30, 0, 2, 161, 0)),
    }
    parsed = MagicMock(entries=[entry])
    monkeypatch.setattr(feed_importer, "_fetch_feed_content", lambda _url: b"<rss />")
    monkeypatch.setattr(feed_importer.feedparser, "parse", lambda _url: parsed)

    entries = feed_importer.parse_feed("https://example.com/feed.xml")

    assert len(entries) == 1
    assert entries[0].published_at.year == 2026
    assert entries[0].published_at.hour == 12


def test_parse_feed_fetches_with_timeout(monkeypatch):
    captured = {}

    class FakeResponse:
        content = b"<rss />"

        def raise_for_status(self):
            captured["raise_for_status"] = True

    class FakeClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, url):
            captured["url"] = url
            return FakeResponse()

    monkeypatch.setattr(feed_importer.httpx, "Client", FakeClient)
    monkeypatch.setattr(feed_importer.settings, "feed_fetch_timeout_seconds", 7)

    assert feed_importer._fetch_feed_content("https://example.com/feed.xml") == b"<rss />"
    assert captured["url"] == "https://example.com/feed.xml"
    assert captured["raise_for_status"] is True
    assert captured["client_kwargs"]["timeout"] == 7
    assert captured["client_kwargs"]["follow_redirects"] is True
