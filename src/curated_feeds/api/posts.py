from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.config import settings
from curated_feeds.database import get_db
from curated_feeds.models import Post
from curated_feeds.schemas import PostDetailResponse, PostResponse

router = APIRouter(prefix="/posts", tags=["posts"])


@router.get("", response_model=list[PostResponse])
async def list_posts(
    source_id: int | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    min_visible_date = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        hours=settings.visible_post_max_age_hours
    )
    post_date = func.coalesce(Post.published_at, Post.created_at)
    stmt = (
        select(Post)
        .where(Post.is_visible == True)
        .where(post_date >= min_visible_date)
        .order_by(post_date.desc())
        .offset(offset)
        .limit(limit)
    )
    if source_id is not None:
        stmt = stmt.where(Post.source_id == source_id)
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{post_id}", response_model=PostDetailResponse)
async def get_post(post_id: int, db: AsyncSession = Depends(get_db)):
    post = await db.get(Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found.")
    return post
