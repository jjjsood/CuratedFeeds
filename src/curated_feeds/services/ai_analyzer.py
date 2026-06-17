import json
import os

import anthropic
import logging

from curated_feeds.config import settings

logger = logging.getLogger(__name__)

_client: anthropic.AsyncAnthropic | None = None


def _read_claude_token() -> str | None:
    try:
        path = os.path.expanduser("~/.claude/.credentials.json")
        with open(path) as f:
            data = json.load(f)
        return data["claudeAiOauth"]["accessToken"]
    except Exception:
        return None


def get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        # Prefer explicit API key over OAuth token to avoid conflict with claude CLI subprocess
        if settings.anthropic_api_key:
            _client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        else:
            token = settings.anthropic_auth_token or _read_claude_token()
            if token:
                _client = anthropic.AsyncAnthropic(auth_token=token)
            else:
                _client = anthropic.AsyncAnthropic()
    return _client


_TOOL = {
    "name": "analyse_post",
    "description": "Analyse a news/blog post and return structured metadata.",
    "input_schema": {
        "type": "object",
        "properties": {
            "tldr": {"type": "string", "description": "1–2 sentence summary of the post."},
            "keywords": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 5,
                "description": "Up to 5 topic keywords.",
            },
            "post_score": {
                "type": "number",
                "description": (
                    "Relevance to THIS reader (per the supplied profile and topics) "
                    "combined with article quality, 0–10. Be critical and use the "
                    "full range: 8–10 exceptional and highly relevant; 6–7 solid and "
                    "relevant; 4–5 mediocre or only tangentially relevant; 0–3 "
                    "irrelevant, shallow, or low quality. Reserve 8+ for posts that "
                    "clearly match the reader's interests."
                ),
            },
        },
        "required": ["tldr", "keywords", "post_score"],
    },
}


async def analyze(
    title: str,
    content: str | None,
    reader_profile: str | None = None,
    topics: str | None = None,
) -> dict:
    """Return dict with tldr, keywords, post_score. Falls back to defaults on error.

    The reader profile and topics drive the relevance component of post_score; when
    omitted, scoring falls back to quality only.
    """
    body = content[:4000] if content else "(no content available)"
    prompt = f"Title: {title}\n\nContent:\n{body}"

    system = (
        "You score blog/news posts for a personalized curated feed. "
        "Judge each post by how relevant it is to the reader described below and "
        "by its quality, and be critical.\n\n"
        f"Reader profile:\n{reader_profile or '(none provided)'}\n\n"
        f"Reader topics:\n{topics or '(none provided)'}\n\n"
        f"Write the tldr summary in {settings.summary_language}."
    )

    try:
        response = await get_client().messages.create(
            model="claude-haiku-4-5",
            max_tokens=512,
            system=system,
            tools=[_TOOL],
            tool_choice={"type": "tool", "name": "analyse_post"},
            messages=[{"role": "user", "content": prompt}],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "analyse_post":
                inp = block.input
                return {
                    "tldr": str(inp.get("tldr", "")),
                    "keywords": list(inp.get("keywords", []))[:5],
                    "post_score": float(inp.get("post_score", 5.0)),
                }
    except Exception as exc:
        logger.warning(
            "ai_analyzer.analyze failed title=%r exc_type=%s exc=%s",
            title[:50], type(exc).__name__, exc
        )

    return {"tldr": None, "keywords": [], "post_score": 5.0}
