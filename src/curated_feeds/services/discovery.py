import asyncio
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.config import settings
from curated_feeds.models import Post, Source, SourceStatus
from curated_feeds.services import ai_analyzer, content_fetcher, deduplicator, feed_resolver, profile_store, scorer

logger = logging.getLogger(__name__)


def _host(url: str | None) -> str:
    """Lowercased hostname without a leading ``www.``; empty string if unparseable."""
    if not url:
        return ""
    hostname = urlparse(url).hostname or ""
    return hostname.lower().removeprefix("www.")


async def fetch_known_domains(session: AsyncSession) -> list[str]:
    """Sorted hostnames of every known Source.url, Post.url, and Post.canonical_url.

    Used to steer discovery away from sources/articles already in the system.
    """
    domains: set[str] = set()
    for column in (Source.url, Post.url, Post.canonical_url):
        result = await session.execute(select(column).distinct())
        for (value,) in result.all():
            host = _host(value)
            if host:
                domains.add(host)
    return sorted(domains)


@dataclass
class DiscoveryCandidate:
    url: str
    title: str
    summary: str | None = None
    source_name: str | None = None
    source_url: str | None = None
    feed_url: str | None = None
    published_at: datetime | None = None


DISCOVERY_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "url": {"type": "string"},
                    "title": {"type": "string"},
                    "summary": {"type": ["string", "null"]},
                    "source_name": {"type": ["string", "null"]},
                    "source_url": {"type": ["string", "null"]},
                    "feed_url": {"type": ["string", "null"]},
                    "published_at": {"type": ["string", "null"]},
                },
                "required": ["url", "title"],
            },
        },
    },
    "required": ["candidates"],
}


def _is_http_url(value: str | None) -> bool:
    if not value:
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _source_name_from_url(url: str) -> str:
    return urlparse(url).netloc.removeprefix("www.") or "Web Discovery"


def source_url_for_candidate(candidate: DiscoveryCandidate) -> str:
    return candidate.feed_url or candidate.source_url or _origin(candidate.url)


def source_name_for_candidate(candidate: DiscoveryCandidate) -> str:
    return candidate.source_name or _source_name_from_url(source_url_for_candidate(candidate))


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _extract_json_object(text: str) -> dict:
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
    raise ValueError("Claude search did not return a JSON object.")


def _extract_claude_payload(text: str) -> dict:
    payload = _extract_json_object(text)
    structured_output = payload.get("structured_output")
    if isinstance(structured_output, dict):
        return structured_output

    result = payload.get("result")
    if isinstance(result, str):
        return _extract_json_object(result)

    return payload


def _candidate_from_raw(raw: object) -> DiscoveryCandidate | None:
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()
    title = str(raw.get("title") or "").strip()
    if not _is_http_url(url) or not title:
        return None

    source_url = str(raw.get("source_url") or "").strip() or None
    feed_url = str(raw.get("feed_url") or "").strip() or None
    if not _is_http_url(source_url):
        source_url = None
    if not _is_http_url(feed_url):
        feed_url = None

    return DiscoveryCandidate(
        url=url,
        title=title,
        summary=str(raw.get("summary") or "").strip() or None,
        source_name=str(raw.get("source_name") or "").strip() or None,
        source_url=source_url,
        feed_url=feed_url,
        published_at=_parse_datetime(raw.get("published_at")),
    )


def parse_search_output(text: str) -> list[DiscoveryCandidate]:
    payload = _extract_claude_payload(text)
    raw_candidates = payload.get("candidates", [])
    if not isinstance(raw_candidates, list):
        raise ValueError("Claude search JSON must contain a candidates array.")
    candidates: list[DiscoveryCandidate] = []
    seen_urls: set[str] = set()
    for raw in raw_candidates:
        candidate = _candidate_from_raw(raw)
        if candidate is None or candidate.url in seen_urls:
            continue
        candidates.append(candidate)
        seen_urls.add(candidate.url)
    return candidates


def build_search_prompt(
    reader_profile: str,
    topics: str,
    limit: int,
    exclude_domains: Sequence[str] | None = None,
) -> str:
    prompt = f"""
/curated-feed-discovery

Reader profile:
{reader_profile}

Search topics:
{topics}

Limit: {limit}
""".strip()
    if exclude_domains:
        domains = ", ".join(exclude_domains)
        prompt += (
            "\n\nExclude (already covered): do NOT return articles whose URL host "
            "matches any of these domains. Find NEW sources not in this list:\n"
            f"{domains}"
        )
    return prompt


def _truncate_for_log(value: str, max_chars: int) -> str:
    if len(value) <= max_chars:
        return value
    return f"{value[:max_chars]}... [truncated {len(value) - max_chars} chars]"


def _log_raw_claude_output(run_id: str, stdout: str, stderr: str) -> None:
    if not settings.discovery_audit_log_raw:
        return
    max_chars = max(settings.discovery_audit_log_max_chars, 0)
    logger.debug(
        "Claude discovery raw stdout run_id=%s stdout=%r",
        run_id,
        _truncate_for_log(stdout, max_chars),
    )
    if stderr:
        logger.debug(
            "Claude discovery raw stderr run_id=%s stderr=%r",
            run_id,
            _truncate_for_log(stderr, max_chars),
        )


def _candidate_audit_summary(candidates: Sequence[DiscoveryCandidate]) -> str:
    if not settings.discovery_audit_log_candidate_urls:
        return "candidate_urls=disabled"
    urls = [candidate.url for candidate in candidates]
    return "candidate_urls=" + json.dumps(urls, ensure_ascii=True)


class DiscoveryTimeoutError(RuntimeError):
    """Raised when a single Claude discovery attempt exceeds its timeout."""


async def _run_claude_discovery_once(
    prompt: str, run_id: str, attempt: int, max_attempts: int
) -> list[DiscoveryCandidate]:
    started_at = time.perf_counter()
    logger.info(
        "Claude discovery attempt run_id=%s attempt=%s/%s timeout_seconds=%s",
        run_id,
        attempt,
        max_attempts,
        settings.discovery_search_timeout_seconds,
    )
    proc = await asyncio.create_subprocess_exec(
        "claude",
        "-p",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(DISCOVERY_OUTPUT_SCHEMA),
        "--tools",
        "WebSearch,WebFetch",
        "--allowedTools",
        "WebSearch,WebFetch",
        "--permission-mode",
        "auto",
        "--max-turns",
        "8",
        prompt,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(),
            timeout=settings.discovery_search_timeout_seconds,
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        elapsed_ms = int((time.perf_counter() - started_at) * 1000)
        logger.warning(
            "Claude discovery timed out run_id=%s attempt=%s/%s elapsed_ms=%s timeout_seconds=%s",
            run_id,
            attempt,
            max_attempts,
            elapsed_ms,
            settings.discovery_search_timeout_seconds,
        )
        raise DiscoveryTimeoutError("Claude search timed out.")

    elapsed_ms = int((time.perf_counter() - started_at) * 1000)
    stdout_text = stdout.decode("utf-8", errors="replace")
    stderr_text = stderr.decode("utf-8", errors="replace")
    _log_raw_claude_output(run_id, stdout_text, stderr_text)

    if proc.returncode != 0:
        detail = stderr_text.strip()
        logger.error(
            "Claude discovery failed run_id=%s attempt=%s/%s returncode=%s elapsed_ms=%s stderr=%r",
            run_id,
            attempt,
            max_attempts,
            proc.returncode,
            elapsed_ms,
            _truncate_for_log(detail, settings.discovery_audit_log_max_chars),
        )
        raise RuntimeError(f"Claude search failed: {detail or proc.returncode}")

    candidates = parse_search_output(stdout_text)
    logger.info(
        "Claude discovery completed run_id=%s attempt=%s/%s elapsed_ms=%s candidates=%s %s",
        run_id,
        attempt,
        max_attempts,
        elapsed_ms,
        len(candidates),
        _candidate_audit_summary(candidates),
    )
    return candidates


async def search_with_claude(
    reader_profile: str,
    topics: str,
    limit: int,
    exclude_domains: Sequence[str] | None = None,
) -> list[DiscoveryCandidate]:
    prompt = build_search_prompt(reader_profile, topics, limit, exclude_domains)
    run_id = uuid4().hex[:12]
    max_attempts = max(settings.discovery_max_attempts, 1)
    backoff = max(settings.discovery_retry_backoff_seconds, 0.0)
    logger.info(
        "Claude discovery started run_id=%s limit=%s max_attempts=%s timeout_seconds=%s",
        run_id,
        limit,
        max_attempts,
        settings.discovery_search_timeout_seconds,
    )
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await _run_claude_discovery_once(prompt, run_id, attempt, max_attempts)
        except DiscoveryTimeoutError as exc:
            # Timeouts already consumed the full budget; retrying multiplies the
            # wall-clock cost, so only retry when explicitly enabled.
            if not settings.discovery_retry_on_timeout:
                raise
            last_exc = exc
        except (RuntimeError, ValueError) as exc:
            # Transient CLI failures (non-zero returncode) and malformed JSON
            # output are worth retrying with backoff.
            last_exc = exc
        if attempt < max_attempts:
            delay = backoff * (2 ** (attempt - 1))
            logger.warning(
                "Claude discovery retrying run_id=%s attempt=%s/%s next_delay_s=%.1f reason=%r",
                run_id,
                attempt,
                max_attempts,
                delay,
                str(last_exc),
            )
            if delay > 0:
                await asyncio.sleep(delay)
    assert last_exc is not None
    logger.error(
        "Claude discovery exhausted retries run_id=%s attempts=%s reason=%r",
        run_id,
        max_attempts,
        str(last_exc),
    )
    raise last_exc



async def collect_discovery_candidates(
    limit: int = 10,
    reader_profile: str | None = None,
    topics: str | None = None,
    exclude_domains: Sequence[str] | None = None,
) -> list[DiscoveryCandidate]:
    if reader_profile is None:
        reader_profile = profile_store.read_reader_profile()
    if topics is None:
        topics = profile_store.read_topics()
    return await search_with_claude(reader_profile, topics, limit, exclude_domains)


async def _existing_source(session: AsyncSession, url: str) -> Source | None:
    result = await session.execute(select(Source).where(Source.url == url))
    return result.scalar_one_or_none()


async def _get_or_create_fetch_source(session: AsyncSession, candidate: DiscoveryCandidate) -> Source:
    source_url = source_url_for_candidate(candidate)
    source = await _existing_source(session, source_url)
    if source is not None:
        # Existing source: leave its URL untouched, just reactivate.
        source.status = SourceStatus.active
        return source

    name = source_name_for_candidate(candidate)

    # No seed: new sources start at 0.0 and earn their score from real posts.
    if not settings.feed_resolver_enabled:
        source = Source(url=source_url, name=name, score=0.0, post_count=0, status=SourceStatus.active)
        session.add(source)
        await session.flush()
        return source

    feed_url = await feed_resolver.resolve_feed_url(source_url)
    if feed_url is not None:
        # Resolution may map to a feed URL another source already uses.
        existing = await _existing_source(session, feed_url)
        if existing is not None:
            existing.status = SourceStatus.active
            return existing
        source = Source(url=feed_url, name=name, score=0.0, post_count=0, status=SourceStatus.active)
    else:
        # No live feed found: keep the post, but never fetch this HTML page.
        source = Source(url=source_url, name=name, score=0.0, post_count=0, status=SourceStatus.paused)

    session.add(source)
    await session.flush()
    return source


async def _process_discovery_cache(
    session: AsyncSession,
    candidates: list[DiscoveryCandidate],
    reader_profile: str | None = None,
    topics: str | None = None,
    known_domains: set[str] | None = None,
) -> tuple[int, int, list[str], int]:
    imported = 0
    skipped = 0
    errors: list[str] = []
    touched_sources: set[str] = set()
    seen_urls: set[str] = set()
    seen_canonical_urls: set[str] = set()
    seen_title_hashes: set[str] = set()
    known_domains = known_domains or set()
    import_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        hours=settings.import_max_age_hours
    )

    for candidate in candidates:
        try:
            # Already-covered domain: nothing to import (new posts from known
            # sources arrive via RSS import), so skip before any network work.
            if known_domains and _host(candidate.url) in known_domains:
                skipped += 1
                continue

            # Too old to ever be visible: skip before any fetch or AI scoring.
            if candidate.published_at is not None and candidate.published_at < import_cutoff:
                skipped += 1
                continue
            t_hash = deduplicator.title_hash(candidate.title)
            if candidate.url in seen_urls or t_hash in seen_title_hashes:
                skipped += 1
                continue
            if await deduplicator.is_duplicate(session, candidate.url, None, t_hash):
                skipped += 1
                continue

            canonical_url, full_text = await content_fetcher.fetch_full_text(candidate.url)
            if canonical_url:
                if canonical_url in seen_canonical_urls:
                    skipped += 1
                    continue
                if await deduplicator.is_duplicate(session, candidate.url, canonical_url, t_hash):
                    skipped += 1
                    continue

            seen_urls.add(candidate.url)
            seen_title_hashes.add(t_hash)
            if canonical_url:
                seen_canonical_urls.add(canonical_url)

            content = full_text or candidate.summary
            analysis = await ai_analyzer.analyze(candidate.title, content, reader_profile, topics)
            post_score = float(analysis["post_score"])

            if post_score <= settings.visibility_threshold:
                skipped += 1
                continue

            source = await _get_or_create_fetch_source(session, candidate)
            touched_sources.add(source.url)

            post = Post(
                source_id=source.id,
                url=candidate.url,
                canonical_url=canonical_url,
                title=candidate.title,
                content_text=content,
                title_hash=t_hash,
                published_at=candidate.published_at,
                tldr=analysis["tldr"],
                keywords=analysis["keywords"],
                post_score=post_score,
                is_visible=True,
            )
            session.add(post)
            await scorer.update_source_score(session, source, post_score)
            imported += 1
        except Exception as exc:
            errors.append(f"Error processing discovered post {candidate.url}: {exc}")

    return imported, skipped, errors, len(touched_sources)


async def run_discovery_search(session: AsyncSession, limit: int = 10) -> dict:
    reader_profile = profile_store.read_reader_profile()
    topics = profile_store.read_topics()
    exclude_domains: list[str] = []
    if settings.discovery_exclude_known_domains:
        exclude_domains = await fetch_known_domains(session)
    candidates = await collect_discovery_candidates(limit, reader_profile, topics, exclude_domains)
    imported, skipped, errors, sources_processed = await _process_discovery_cache(
        session, candidates, reader_profile, topics, set(exclude_domains)
    )
    await session.commit()
    return {
        "sources_processed": sources_processed,
        "posts_imported": imported,
        "posts_skipped": skipped,
        "errors": errors,
        "candidates_found": len(candidates),
    }
