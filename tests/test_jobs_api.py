import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from curated_feeds.api import jobs
from curated_feeds.main import app
from curated_feeds.services import workflow_jobs
from curated_feeds.services.workflow_jobs import Job


@pytest.fixture(autouse=True)
def clear_workflow_jobs():
    workflow_jobs._jobs.clear()
    workflow_jobs._tasks.clear()
    yield
    for task in workflow_jobs._tasks.values():
        task.cancel()
    workflow_jobs._jobs.clear()
    workflow_jobs._tasks.clear()


def _job_snapshot(job_id: str = "job-1") -> dict:
    return {
        "id": job_id,
        "job_type": "workflow",
        "status": "queued",
        "discovery_limit": 10,
        "created_at": datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc),
        "started_at": None,
        "finished_at": None,
        "result": None,
        "error": None,
    }


def test_workflow_endpoint_starts_background_job(monkeypatch):
    async def fake_start_workflow_job(discovery_limit):
        assert discovery_limit == 10
        return _job_snapshot()

    monkeypatch.setattr(jobs, "start_workflow_job", fake_start_workflow_job)

    client = TestClient(app)
    response = client.post("/jobs/workflow", json={"discovery_limit": 10})

    assert response.status_code == 202
    assert response.json()["id"] == "job-1"
    assert response.json()["status"] == "queued"
    assert response.json()["result"] is None


def test_workflow_status_endpoint_returns_job(monkeypatch):
    async def fake_get_workflow_job(job_id):
        return _job_snapshot(job_id)

    monkeypatch.setattr(jobs, "get_workflow_job", fake_get_workflow_job)

    client = TestClient(app)
    response = client.get("/jobs/workflow/job-2")

    assert response.status_code == 200
    assert response.json()["id"] == "job-2"


def test_workflow_status_endpoint_returns_404(monkeypatch):
    async def fake_get_workflow_job(_job_id):
        return None

    monkeypatch.setattr(jobs, "get_workflow_job", fake_get_workflow_job)

    client = TestClient(app)
    response = client.get("/jobs/workflow/missing")

    assert response.status_code == 404


def test_workflow_endpoint_returns_queued_before_workflow_completes(monkeypatch):
    """202 response carries status='queued'; workflow runs after response is sent."""

    class _FakeSessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_):
            return None

    async def instant_workflow(session, discovery_limit=10):
        await asyncio.sleep(0)
        return {
            "feed_import": {"sources_processed": 0, "posts_imported": 0, "posts_skipped": 0, "errors": []},
            "discovery": {"sources_processed": 0, "posts_imported": 0, "posts_skipped": 0, "errors": [], "candidates_found": 0},
            "visible_posts": 0,
            "errors": [],
        }

    monkeypatch.setattr(workflow_jobs, "run_manual_workflow", instant_workflow)
    monkeypatch.setattr(workflow_jobs, "AsyncSessionLocal", lambda: _FakeSessionCtx())

    client = TestClient(app)
    response = client.post("/jobs/workflow", json={"discovery_limit": 3})

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["discovery_limit"] == 3
    assert body["result"] is None
    assert body["error"] is None


def test_workflow_endpoint_returns_409_when_job_active():
    """With an active job present, the start endpoints refuse with HTTP 409."""
    workflow_jobs._jobs["existing"] = Job(
        id="existing",
        job_type="workflow",
        status="running",
        created_at=datetime.now(timezone.utc),
    )

    client = TestClient(app)

    for path, payload in (
        ("/jobs/workflow", {"discovery_limit": 3}),
        ("/jobs/import", None),
        ("/jobs/discover", {"limit": 3}),
    ):
        response = client.post(path, json=payload)
        assert response.status_code == 409, path
        assert "already queued or running" in response.json()["detail"]
