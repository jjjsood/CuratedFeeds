from datetime import datetime
from typing import Literal

from pydantic import BaseModel, HttpUrl

from curated_feeds.models import SourceStatus, VoteType


# ── Sources ──────────────────────────────────────────────────────────────────

class SourceCreate(BaseModel):
    url: HttpUrl
    name: str


class SourceUpdate(BaseModel):
    name: str | None = None
    status: SourceStatus | None = None


class SourceResponse(BaseModel):
    id: int
    url: str
    name: str
    score: float
    post_count: int
    status: SourceStatus
    created_at: datetime
    last_fetched_at: datetime | None

    model_config = {"from_attributes": True}


# ── Posts ─────────────────────────────────────────────────────────────────────

class PostResponse(BaseModel):
    id: int
    source_id: int
    url: str
    canonical_url: str | None
    title: str
    tldr: str | None
    keywords: list[str] | None
    post_score: float | None
    is_visible: bool
    published_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class PostDetailResponse(PostResponse):
    content_text: str | None


# ── Feedback ──────────────────────────────────────────────────────────────────

class FeedbackCreate(BaseModel):
    vote: VoteType
    message: str | None = None


class FeedbackResponse(BaseModel):
    id: int
    post_id: int
    vote: VoteType
    message: str | None
    created_at: datetime
    processed_at: datetime | None

    model_config = {"from_attributes": True}


# ── Jobs ──────────────────────────────────────────────────────────────────────

class ImportResult(BaseModel):
    sources_processed: int
    posts_imported: int
    posts_skipped: int
    errors: list[str]


class DiscoveryResult(ImportResult):
    candidates_found: int


class DiscoveryRequest(BaseModel):
    limit: int = 10


class WorkflowRunRequest(BaseModel):
    discovery_limit: int = 10


class ProfileTuningResult(BaseModel):
    comments_processed: int
    reader_profile_updated: bool
    topics_updated: bool
    errors: list[str]


class WorkflowRunResult(BaseModel):
    profile_tuning: ProfileTuningResult
    feed_import: ImportResult
    discovery: DiscoveryResult
    visible_posts: int
    errors: list[str]


class JobSummary(BaseModel):
    id: str
    job_type: Literal["workflow", "import", "discover"]
    status: Literal["queued", "running", "succeeded", "failed"]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None


class WorkflowJobResponse(JobSummary):
    discovery_limit: int
    result: WorkflowRunResult | None


class ImportJobResponse(JobSummary):
    result: ImportResult | None


class DiscoveryJobResponse(JobSummary):
    result: DiscoveryResult | None


class CleanupResult(BaseModel):
    sources_deleted: int
    posts_deleted: int
    feedback_deleted: int
    jobs_cleared: int


class ProfileDocument(BaseModel):
    name: str
    content: str


class ProfileUpdate(BaseModel):
    content: str
