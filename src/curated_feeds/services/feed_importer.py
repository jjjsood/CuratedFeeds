from dataclasses import dataclass
from datetime import datetime
from time import struct_time

import feedparser
import httpx

from curated_feeds.config import settings


@dataclass
class FeedEntry:
    url: str
    title: str
    content: str | None
    published_at: datetime | None


def _datetime_from_struct_time(value: struct_time | None) -> datetime | None:
    if value is None:
        return None
    return datetime(*value[:6])


def _fetch_feed_content(feed_url: str) -> bytes:
    with httpx.Client(
        follow_redirects=True,
        timeout=settings.feed_fetch_timeout_seconds,
        headers={"User-Agent": "CuratedFeeds/1.0"},
    ) as client:
        response = client.get(feed_url)
        response.raise_for_status()
        return response.content


def parse_feed(feed_url: str) -> list[FeedEntry]:
    parsed = feedparser.parse(_fetch_feed_content(feed_url))
    entries: list[FeedEntry] = []
    for entry in parsed.entries:
        url = entry.get("link") or entry.get("id")
        title = entry.get("title", "").strip()
        if not url or not title:
            continue

        content: str | None = None
        entry_content = entry.get("content")
        if entry_content:
            content = entry_content[0].get("value")
        elif entry.get("summary"):
            content = entry.get("summary")

        published_at = _datetime_from_struct_time(
            entry.get("published_parsed") or entry.get("updated_parsed")
        )

        entries.append(
            FeedEntry(url=url, title=title, content=content or None, published_at=published_at)
        )
    return entries
