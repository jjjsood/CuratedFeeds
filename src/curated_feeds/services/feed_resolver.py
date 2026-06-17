import asyncio
import json
import logging
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from uuid import uuid4

import feedparser
import httpx

from curated_feeds.config import settings

logger = logging.getLogger(__name__)

COMMON_FEED_PATHS = [
    "/feed",
    "/feed/",
    "/rss",
    "/rss.xml",
    "/atom.xml",
    "/index.xml",
    "/feed.atom",
    "/blog/feed",
    "/blog/rss.xml",
]

_FEED_LINK_TYPES = {"application/rss+xml", "application/atom+xml"}

FEED_RESOLVER_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"feed_url": {"type": ["string", "null"]}},
    "required": ["feed_url"],
}


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _is_http_url(value: str | None) -> bool:
    if not value:
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


class _FeedLinkParser(HTMLParser):
    """Collect hrefs of <link rel="alternate" type="application/(rss|atom)+xml">."""

    def __init__(self) -> None:
        super().__init__()
        self.feed_hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "link":
            return
        attr = {key.lower(): (value or "") for key, value in attrs}
        rel = attr.get("rel", "").lower()
        type_ = attr.get("type", "").lower()
        href = attr.get("href")
        if href and "alternate" in rel.split() and type_ in _FEED_LINK_TYPES:
            self.feed_hrefs.append(href)


def _discover_feed_links(html: str) -> list[str]:
    parser = _FeedLinkParser()
    try:
        parser.feed(html)
    except Exception:
        return parser.feed_hrefs
    return parser.feed_hrefs


def _content_has_entries(content: bytes) -> bool:
    parsed = feedparser.parse(content)
    return bool(parsed.entries)


async def _fetch(client: httpx.AsyncClient, url: str) -> httpx.Response | None:
    try:
        response = await client.get(url)
        response.raise_for_status()
    except Exception:
        return None
    return response


async def _validate_feed(client: httpx.AsyncClient, url: str) -> bool:
    response = await _fetch(client, url)
    if response is None:
        return False
    return await asyncio.to_thread(_content_has_entries, response.content)


def _extract_json_object(text: str) -> dict | None:
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _parse_agent_feed_url(text: str) -> str | None:
    payload = _extract_json_object(text)
    if payload is None:
        return None
    structured = payload.get("structured_output")
    if isinstance(structured, dict):
        payload = structured
    else:
        result = payload.get("result")
        if isinstance(result, str):
            nested = _extract_json_object(result)
            if nested is not None:
                payload = nested
    feed_url = payload.get("feed_url")
    if isinstance(feed_url, str) and _is_http_url(feed_url.strip()):
        return feed_url.strip()
    return None


async def _resolve_with_agent(source_url: str) -> str | None:
    """Claude CLI fallback. Mirrors discovery subprocess + auth handling."""
    run_id = uuid4().hex[:12]
    prompt = (
        "Find the RSS or Atom feed URL for this website. "
        "Return the single most likely working feed URL, or null if none exists.\n\n"
        f"Website: {source_url}"
    )
    started_at = time.perf_counter()
    logger.info(
        "Feed resolver agent started run_id=%s source_url=%s timeout_seconds=%s",
        run_id,
        source_url,
        settings.feed_resolver_agent_timeout_seconds,
    )
    proc = await asyncio.create_subprocess_exec(
        "claude",
        "-p",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(FEED_RESOLVER_OUTPUT_SCHEMA),
        "--tools",
        "WebSearch,WebFetch",
        "--allowedTools",
        "WebSearch,WebFetch",
        "--permission-mode",
        "auto",
        "--max-turns",
        "6",
        prompt,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(),
            timeout=settings.feed_resolver_agent_timeout_seconds,
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        logger.warning("Feed resolver agent timed out run_id=%s", run_id)
        return None

    elapsed_ms = int((time.perf_counter() - started_at) * 1000)
    if proc.returncode != 0:
        logger.warning(
            "Feed resolver agent failed run_id=%s returncode=%s stderr=%r",
            run_id,
            proc.returncode,
            stderr.decode("utf-8", errors="replace").strip(),
        )
        return None

    feed_url = _parse_agent_feed_url(stdout.decode("utf-8", errors="replace"))
    logger.info(
        "Feed resolver agent completed run_id=%s elapsed_ms=%s feed_url=%s",
        run_id,
        elapsed_ms,
        feed_url,
    )
    return feed_url


async def resolve_feed_url(source_url: str) -> str | None:
    """Return a verified RSS/Atom feed URL for source_url, or None if none found.

    Strategy, cheapest first: already-a-feed, HTML <link> autodiscovery,
    common feed paths, then Claude agent fallback. Every candidate is fetched
    and parsed; only a feed with entries is returned.
    """
    timeout = settings.feed_resolver_timeout_seconds
    headers = {"User-Agent": "CuratedFeeds/1.0"}
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, headers=headers) as client:
        # Step 1 + 2: fetch once, treat as feed or scan for <link> autodiscovery.
        response = await _fetch(client, source_url)
        if response is not None:
            if await asyncio.to_thread(_content_has_entries, response.content):
                return source_url
            for href in _discover_feed_links(response.text):
                candidate = urljoin(source_url, href)
                if await _validate_feed(client, candidate):
                    return candidate

        # Step 3: probe common feed paths relative to the site origin.
        origin = _origin(source_url)
        seen: set[str] = set()
        for path in COMMON_FEED_PATHS:
            candidate = urljoin(origin + "/", path.lstrip("/"))
            if candidate in seen:
                continue
            seen.add(candidate)
            if await _validate_feed(client, candidate):
                return candidate

    # Step 4: Claude agent fallback. Validate its answer before trusting it.
    if settings.feed_resolver_agent_enabled:
        candidate = await _resolve_with_agent(source_url)
        if candidate:
            async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, headers=headers) as client:
                if await _validate_feed(client, candidate):
                    return candidate

    return None
