import hashlib
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.models import Post


def _normalise_title(title: str) -> str:
    return re.sub(r"\s+", " ", title.lower().strip())


def title_hash(title: str) -> str:
    return hashlib.sha256(_normalise_title(title).encode()).hexdigest()


async def is_duplicate(session: AsyncSession, url: str, canonical_url: str | None, t_hash: str) -> bool:
    conditions = [Post.url == url, Post.title_hash == t_hash]
    if canonical_url:
        conditions.append(Post.canonical_url == canonical_url)

    for cond in conditions:
        result = await session.execute(select(Post.id).where(cond).limit(1))
        if result.scalar_one_or_none() is not None:
            return True
    return False
