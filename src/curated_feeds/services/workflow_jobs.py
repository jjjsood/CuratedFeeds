import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from curated_feeds.database import AsyncSessionLocal
from curated_feeds.services.discovery import run_discovery_search
from curated_feeds.services.pipeline import run_full_import
from curated_feeds.services.workflow import run_manual_workflow


class JobInProgressError(Exception):
    """Raised when a new job is requested while another job is still active."""

    pass


@dataclass
class Job:
    id: str
    job_type: str  # "workflow", "import", "discover"
    status: str
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    params: dict = field(default_factory=dict)
    result: dict | None = None
    error: str | None = None


_jobs: dict[str, Job] = {}
_tasks: dict[str, asyncio.Task] = {}
_lock = asyncio.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _snapshot(job: Job) -> dict:
    d = {
        "id": job.id,
        "job_type": job.job_type,
        "status": job.status,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "result": job.result,
        "error": job.error,
    }
    d.update(job.params)
    return d


def _set_running(job: Job) -> None:
    job.status = "running"
    job.started_at = _now()


def _set_succeeded(job: Job, result: dict) -> None:
    job.status = "succeeded"
    job.finished_at = _now()
    job.result = result


def _set_failed(job: Job, exc: Exception) -> None:
    job.status = "failed"
    job.finished_at = _now()
    job.error = str(exc)


async def _run_workflow_job(job_id: str) -> None:
    async with _lock:
        _set_running(_jobs[job_id])
    try:
        async with AsyncSessionLocal() as session:
            result = await run_manual_workflow(session, discovery_limit=_jobs[job_id].params.get("discovery_limit", 10))
    except Exception as exc:
        async with _lock:
            _set_failed(_jobs[job_id], exc)
    else:
        async with _lock:
            _set_succeeded(_jobs[job_id], result)
    finally:
        async with _lock:
            _tasks.pop(job_id, None)


async def _run_import_job(job_id: str) -> None:
    async with _lock:
        _set_running(_jobs[job_id])
    try:
        async with AsyncSessionLocal() as session:
            result = await run_full_import(session)
    except Exception as exc:
        async with _lock:
            _set_failed(_jobs[job_id], exc)
    else:
        async with _lock:
            _set_succeeded(_jobs[job_id], result)
    finally:
        async with _lock:
            _tasks.pop(job_id, None)


async def _run_discover_job(job_id: str) -> None:
    async with _lock:
        _set_running(_jobs[job_id])
    try:
        async with AsyncSessionLocal() as session:
            result = await run_discovery_search(session, limit=_jobs[job_id].params.get("limit", 10))
    except Exception as exc:
        async with _lock:
            _set_failed(_jobs[job_id], exc)
    else:
        async with _lock:
            _set_succeeded(_jobs[job_id], result)
    finally:
        async with _lock:
            _tasks.pop(job_id, None)


async def start_workflow_job(discovery_limit: int = 10) -> dict:
    job = Job(
        id=uuid4().hex,
        job_type="workflow",
        status="queued",
        created_at=_now(),
        params={"discovery_limit": max(1, min(discovery_limit, 50))},
    )
    async with _lock:
        if any(j.status in ("queued", "running") for j in _jobs.values()):
            raise JobInProgressError("A job is already queued or running; only one job runs at a time.")
        _jobs[job.id] = job
    snapshot = _snapshot(job)
    _tasks[job.id] = asyncio.create_task(_run_workflow_job(job.id))
    return snapshot


async def start_import_job() -> dict:
    job = Job(
        id=uuid4().hex,
        job_type="import",
        status="queued",
        created_at=_now(),
    )
    async with _lock:
        if any(j.status in ("queued", "running") for j in _jobs.values()):
            raise JobInProgressError("A job is already queued or running; only one job runs at a time.")
        _jobs[job.id] = job
    snapshot = _snapshot(job)
    _tasks[job.id] = asyncio.create_task(_run_import_job(job.id))
    return snapshot


async def start_discover_job(limit: int = 10) -> dict:
    job = Job(
        id=uuid4().hex,
        job_type="discover",
        status="queued",
        created_at=_now(),
        params={"limit": max(1, min(limit, 50))},
    )
    async with _lock:
        if any(j.status in ("queued", "running") for j in _jobs.values()):
            raise JobInProgressError("A job is already queued or running; only one job runs at a time.")
        _jobs[job.id] = job
    snapshot = _snapshot(job)
    _tasks[job.id] = asyncio.create_task(_run_discover_job(job.id))
    return snapshot


async def get_workflow_job(job_id: str) -> dict | None:
    async with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return None
        return _snapshot(job)


async def get_job(job_id: str) -> dict | None:
    async with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return None
        return _snapshot(job)


async def list_jobs() -> list[dict]:
    async with _lock:
        return [_snapshot(j) for j in _jobs.values()]


async def count_active_jobs() -> int:
    """Number of jobs still queued or running."""
    async with _lock:
        return sum(1 for j in _jobs.values() if j.status in ("queued", "running"))


async def clear_jobs() -> int:
    """Drop all finished (succeeded/failed) jobs from the in-memory store.

    Active (queued/running) jobs are kept so a cleanup never orphans a live task.
    Returns the number of jobs removed.
    """
    async with _lock:
        finished = [jid for jid, j in _jobs.items() if j.status not in ("queued", "running")]
        for jid in finished:
            _jobs.pop(jid, None)
        return len(finished)
