from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.database import get_db
from curated_feeds.models import Feedback, Post, VoteType
from curated_feeds.schemas import FeedbackCreate, FeedbackResponse

router = APIRouter(prefix="/posts", tags=["feedback"])

# Feedback overrides the post score: an upvote pins it to the max, a downvote to the min.
FEEDBACK_POST_SCORE = {VoteType.up: 10.0, VoteType.down: 1.0}


@router.post("/{post_id}/feedback", response_model=FeedbackResponse, status_code=status.HTTP_201_CREATED)
async def submit_feedback(post_id: int, body: FeedbackCreate, db: AsyncSession = Depends(get_db)):
    post = await db.get(Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found.")
    feedback = Feedback(post_id=post_id, vote=body.vote, message=body.message)
    db.add(feedback)
    post.post_score = FEEDBACK_POST_SCORE[body.vote]
    await db.commit()
    await db.refresh(feedback)
    return feedback
