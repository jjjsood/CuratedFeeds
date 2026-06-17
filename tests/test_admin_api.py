from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from curated_feeds.api import admin
from curated_feeds.database import get_db
from curated_feeds.main import app


def test_cleanup_refused_while_job_active(monkeypatch):
    async def fake_count():
        return 2

    async def fake_db():  # 409 path never queries the DB
        yield None

    monkeypatch.setattr(admin, "count_active_jobs", fake_count)
    app.dependency_overrides[get_db] = fake_db
    try:
        client = TestClient(app)
        response = client.post("/admin/cleanup")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "queued or running" in response.json()["detail"]


def test_cleanup_full_reset_deletes_all_and_clears_jobs(monkeypatch):
    session = AsyncMock()
    session.scalar = AsyncMock(side_effect=[17, 2574, 0])  # sources, posts, feedback

    async def fake_db():
        yield session

    async def fake_count():
        return 0

    async def fake_clear():
        return 5

    monkeypatch.setattr(admin, "count_active_jobs", fake_count)
    monkeypatch.setattr(admin, "clear_jobs", fake_clear)
    app.dependency_overrides[get_db] = fake_db
    try:
        client = TestClient(app)
        response = client.post("/admin/cleanup")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "sources_deleted": 17,
        "posts_deleted": 2574,
        "feedback_deleted": 0,
        "jobs_cleared": 5,
    }
    assert session.execute.await_count == 3  # feedback, posts, sources deletes
    session.commit.assert_awaited_once()
