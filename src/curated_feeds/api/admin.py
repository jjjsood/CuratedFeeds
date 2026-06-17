from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.database import get_db
from curated_feeds.models import Feedback, Post, Source
from curated_feeds.schemas import CleanupResult
from curated_feeds.services.workflow_jobs import clear_jobs, count_active_jobs

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/cleanup", response_model=CleanupResult)
async def cleanup(db: AsyncSession = Depends(get_db)):
    """Full reset: delete all sources, posts and feedback, and clear finished jobs.

    Refuses while a job is still queued or running, so a cleanup never races a
    live import or workflow. After a successful cleanup the database is empty and
    the next workflow run repopulates everything from discovery.
    """
    active = await count_active_jobs()
    if active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{active} job(s) still queued or running. Wait for them to finish before cleanup.",
        )

    sources_deleted = await db.scalar(select(func.count()).select_from(Source)) or 0
    posts_deleted = await db.scalar(select(func.count()).select_from(Post)) or 0
    feedback_deleted = await db.scalar(select(func.count()).select_from(Feedback)) or 0

    # Delete in FK-safe order: feedback -> posts -> sources.
    await db.execute(delete(Feedback))
    await db.execute(delete(Post))
    await db.execute(delete(Source))
    await db.commit()

    jobs_cleared = await clear_jobs()

    return CleanupResult(
        sources_deleted=sources_deleted,
        posts_deleted=posts_deleted,
        feedback_deleted=feedback_deleted,
        jobs_cleared=jobs_cleared,
    )
