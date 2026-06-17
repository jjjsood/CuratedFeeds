"""Fold reader feedback comments into the discovery profiles.

After a reader rates posts and leaves comments, the next workflow run hands all
unprocessed comments to a second Claude agent. The agent rewrites
`reader_profile.md` and `topics.md` so future discovery searches match the
reader's stated preferences more closely. Comments are marked processed so each
one is only applied once.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.config import settings
from curated_feeds.models import Feedback, Post, VoteType
from curated_feeds.services import ai_analyzer, profile_store

logger = logging.getLogger(__name__)


_PROFILE_TOOL = {
    "name": "revise_profiles",
    "description": (
        "Return the full revised reader profile and topics markdown documents, "
        "rewritten so future article discovery better matches the reader's "
        "feedback. Return complete documents, never diffs."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "reader_profile": {
                "type": "string",
                "description": "Full revised reader_profile.md content.",
            },
            "topics": {
                "type": "string",
                "description": "Full revised topics.md content.",
            },
            "summary_of_changes": {
                "type": "string",
                "description": "One or two sentences on what changed and why.",
            },
        },
        "required": ["reader_profile", "topics"],
    },
}

_SYSTEM_PROMPT = (
    "You are a careful editor maintaining two markdown documents that steer an "
    "automated article-discovery system: a reader profile and a topics file. "
    "Reader feedback comments are given to you with their vote direction. "
    "Up votes mean 'find more like this'; down votes mean 'find less like this'. "
    "Adjust both documents so future discovery matches these preferences better. "
    "Preserve the existing structure, headings, and markdown style. Keep both "
    "documents coherent and general — do not overfit to a single comment or "
    "paste raw comment text in. Return the complete revised content of each file."
)


def _empty_result() -> dict:
    return {
        "comments_processed": 0,
        "reader_profile_updated": False,
        "topics_updated": False,
        "errors": [],
    }


async def collect_unprocessed_feedback(session: AsyncSession) -> list[tuple[Feedback, Post]]:
    """Return (feedback, post) pairs for comments not yet applied to profiles."""
    stmt = (
        select(Feedback, Post)
        .join(Post, Feedback.post_id == Post.id)
        .where(Feedback.processed_at.is_(None))
        .where(Feedback.message.is_not(None))
        .where(func.trim(Feedback.message) != "")
        .order_by(Feedback.created_at.asc())
        .limit(max(1, settings.profile_tuner_max_comments))
    )
    result = await session.execute(stmt)
    return list(result.all())


def _format_comments(pairs: list[tuple[Feedback, Post]]) -> str:
    lines: list[str] = []
    for feedback, post in pairs:
        vote = "UP" if feedback.vote == VoteType.up else "DOWN"
        keywords = ", ".join(post.keywords or []) or "—"
        message = (feedback.message or "").strip()
        lines.append(
            f'- [{vote}] "{message}" — post: "{post.title}" (keywords: {keywords})'
        )
    return "\n".join(lines)


def _build_prompt(reader_profile: str, topics: str, pairs: list[tuple[Feedback, Post]]) -> str:
    return (
        "Current reader_profile.md:\n"
        f"{reader_profile}\n\n"
        "Current topics.md:\n"
        f"{topics}\n\n"
        "Reader feedback comments to apply:\n"
        f"{_format_comments(pairs)}"
    )


async def _revise_with_agent(reader_profile: str, topics: str, pairs: list[tuple[Feedback, Post]]) -> dict | None:
    """Call the tuning agent. Returns its tool input, or None on failure."""
    response = await ai_analyzer.get_client().messages.create(
        model=settings.profile_tuner_model,
        max_tokens=4096,
        system=_SYSTEM_PROMPT,
        tools=[_PROFILE_TOOL],
        tool_choice={"type": "tool", "name": "revise_profiles"},
        messages=[{"role": "user", "content": _build_prompt(reader_profile, topics, pairs)}],
    )
    for block in response.content:
        if block.type == "tool_use" and block.name == "revise_profiles":
            return dict(block.input)
    return None


async def tune_profiles(session: AsyncSession) -> dict:
    """Apply all pending feedback comments to the discovery profiles.

    No-op (and no agent call) when tuning is disabled or no comments are pending.
    On agent failure, comments stay unprocessed so they retry next run.
    """
    if not settings.profile_tuning_enabled:
        return _empty_result()

    pairs = await collect_unprocessed_feedback(session)
    if not pairs:
        return _empty_result()

    reader_profile = profile_store.read_reader_profile()
    topics = profile_store.read_topics()

    logger.info("Profile tuner started comments=%s model=%s", len(pairs), settings.profile_tuner_model)
    try:
        revised = await _revise_with_agent(reader_profile, topics, pairs)
    except Exception as exc:
        logger.warning("Profile tuner agent failed exc_type=%s exc=%s", type(exc).__name__, exc)
        return {**_empty_result(), "errors": [f"Profile tuning failed: {exc}"]}

    if revised is None:
        logger.warning("Profile tuner agent returned no revision")
        return {**_empty_result(), "errors": ["Profile tuning returned no revision."]}

    new_reader_profile = str(revised.get("reader_profile") or "").strip()
    new_topics = str(revised.get("topics") or "").strip()

    reader_profile_updated = bool(new_reader_profile) and new_reader_profile != reader_profile.strip()
    topics_updated = bool(new_topics) and new_topics != topics.strip()

    if reader_profile_updated:
        profile_store.write_profile("reader-profile", new_reader_profile + "\n")
    if topics_updated:
        profile_store.write_profile("topics", new_topics + "\n")

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for feedback, _post in pairs:
        feedback.processed_at = now
    await session.commit()

    logger.info(
        "Profile tuner completed comments=%s reader_profile_updated=%s topics_updated=%s",
        len(pairs),
        reader_profile_updated,
        topics_updated,
    )
    return {
        "comments_processed": len(pairs),
        "reader_profile_updated": reader_profile_updated,
        "topics_updated": topics_updated,
        "errors": [],
    }
