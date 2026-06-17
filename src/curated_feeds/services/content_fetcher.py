import httpx
import trafilatura


async def fetch_full_text(url: str) -> tuple[str | None, str | None]:
    """Return (canonical_url, text). canonical_url may differ after redirects."""
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15) as client:
            response = await client.get(url, headers={"User-Agent": "CuratedFeeds/1.0"})
            response.raise_for_status()
            canonical_url = str(response.url) if str(response.url) != url else None
            text = trafilatura.extract(response.text, include_comments=False, include_tables=False)
            return canonical_url, text
    except Exception:
        return None, None
