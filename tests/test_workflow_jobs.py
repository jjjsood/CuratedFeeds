import asyncio
from datetime import datetime, timezone

import pytest

from curated_feeds.services import workflow_jobs
from curated_feeds.services.workflow_jobs import Job, JobInProgressError


class _FakeSessionContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *_args):
        return None


@pytest.fixture(autouse=True)
def clear_workflow_jobs():
    workflow_jobs._jobs.clear()
    workflow_jobs._tasks.clear()
    yield
    for task in workflow_jobs._tasks.values():
        task.cancel()
    workflow_jobs._jobs.clear()
    workflow_jobs._tasks.clear()


@pytest.mark.asyncio
async def test_workflow_job_runs_in_background(monkeypatch):
    async def fake_run(_session, discovery_limit):
        await asyncio.sleep(0)
        return {
            "feed_import": {
                "sources_processed": 0,
                "posts_imported": 0,
                "posts_skipped": 0,
                "errors": [],
            },
            "discovery": {
                "sources_processed": 0,
                "posts_imported": 0,
                "posts_skipped": 0,
                "errors": [],
                "candidates_found": discovery_limit,
            },
            "visible_posts": 0,
            "errors": [],
        }

    monkeypatch.setattr(workflow_jobs, "AsyncSessionLocal", lambda: _FakeSessionContext())
    monkeypatch.setattr(workflow_jobs, "run_manual_workflow", fake_run)

    created = await workflow_jobs.start_workflow_job(discovery_limit=99)

    assert created["status"] == "queued"
    assert created["discovery_limit"] == 50

    for _ in range(10):
        status = await workflow_jobs.get_workflow_job(created["id"])
        if status["status"] == "succeeded":
            break
        await asyncio.sleep(0)

    assert status["status"] == "succeeded"
    assert status["result"]["discovery"]["candidates_found"] == 50
    assert status["error"] is None


@pytest.mark.asyncio
async def test_workflow_job_captures_failure(monkeypatch):
    async def fake_run(_session, discovery_limit):
        raise RuntimeError("boom")

    monkeypatch.setattr(workflow_jobs, "AsyncSessionLocal", lambda: _FakeSessionContext())
    monkeypatch.setattr(workflow_jobs, "run_manual_workflow", fake_run)

    created = await workflow_jobs.start_workflow_job(discovery_limit=3)

    for _ in range(10):
        status = await workflow_jobs.get_workflow_job(created["id"])
        if status["status"] == "failed":
            break
        await asyncio.sleep(0)

    assert status["status"] == "failed"
    assert status["error"] == "boom"
    assert status["result"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("active_status", ["queued", "running"])
async def test_start_job_refused_while_another_active(active_status):
    """With an active job in _jobs, starting any new job raises JobInProgressError."""
    workflow_jobs._jobs.clear()
    workflow_jobs._jobs["existing"] = Job(
        id="existing",
        job_type="workflow",
        status=active_status,
        created_at=datetime.now(timezone.utc),
    )

    with pytest.raises(JobInProgressError):
        await workflow_jobs.start_import_job()
    with pytest.raises(JobInProgressError):
        await workflow_jobs.start_discover_job()
    with pytest.raises(JobInProgressError):
        await workflow_jobs.start_workflow_job()

    # Refused jobs must not have been inserted.
    assert list(workflow_jobs._jobs.keys()) == ["existing"]
