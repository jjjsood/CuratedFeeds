from unittest.mock import AsyncMock

import pytest

from curated_feeds.schemas import WorkflowRunResult
from curated_feeds.services import workflow


def _no_op_tuning():
    return {
        "comments_processed": 0,
        "reader_profile_updated": False,
        "topics_updated": False,
        "errors": [],
    }


@pytest.mark.asyncio
async def test_manual_workflow_tunes_profiles_then_imports_then_discovers(monkeypatch):
    calls = []
    session = AsyncMock()

    async def fake_tune(_session):
        calls.append(("tune", None))
        return {
            "comments_processed": 3,
            "reader_profile_updated": True,
            "topics_updated": False,
            "errors": ["tune warning"],
        }

    async def fake_import(_session):
        calls.append(("import", None))
        return {
            "sources_processed": 4,
            "posts_imported": 6,
            "posts_skipped": 7,
            "errors": ["import warning"],
        }

    async def fake_discovery(_session, limit):
        calls.append(("discovery", limit))
        return {
            "sources_processed": 1,
            "posts_imported": 2,
            "posts_skipped": 3,
            "errors": ["discovery warning"],
            "candidates_found": 5,
        }

    monkeypatch.setattr(workflow, "tune_profiles", fake_tune)
    monkeypatch.setattr(workflow, "run_full_import", fake_import)
    monkeypatch.setattr(workflow, "run_discovery_search", fake_discovery)
    monkeypatch.setattr(workflow, "count_visible_posts", AsyncMock(return_value=8))

    result = await workflow.run_manual_workflow(session, discovery_limit=99)

    # Tuning runs first so discovery searches with the updated profiles.
    assert calls == [("tune", None), ("import", None), ("discovery", 50)]
    assert result["profile_tuning"]["comments_processed"] == 3
    assert result["profile_tuning"]["reader_profile_updated"] is True
    assert result["feed_import"]["sources_processed"] == 4
    assert result["discovery"]["candidates_found"] == 5
    assert result["visible_posts"] == 8
    assert result["errors"] == ["tune warning", "import warning", "discovery warning"]


@pytest.mark.asyncio
async def test_manual_workflow_tuning_failure_does_not_break_workflow(monkeypatch):
    """Profile tuning raising must not abort the run; it degrades to a no-op."""
    session = AsyncMock()

    async def failing_tune(_session):
        raise RuntimeError("tuner exploded")

    async def fake_import(_session):
        return {"sources_processed": 0, "posts_imported": 0, "posts_skipped": 0, "errors": []}

    async def fake_discovery(_session, limit):
        return {
            "sources_processed": 0,
            "posts_imported": 0,
            "posts_skipped": 0,
            "errors": [],
            "candidates_found": 0,
        }

    monkeypatch.setattr(workflow, "tune_profiles", failing_tune)
    monkeypatch.setattr(workflow, "run_full_import", fake_import)
    monkeypatch.setattr(workflow, "run_discovery_search", fake_discovery)
    monkeypatch.setattr(workflow, "count_visible_posts", AsyncMock(return_value=0))

    result = await workflow.run_manual_workflow(session, discovery_limit=10)

    validated = WorkflowRunResult(**result)
    assert validated.profile_tuning.comments_processed == 0
    assert validated.errors == ["tuner exploded"]


@pytest.mark.asyncio
async def test_manual_workflow_discovery_failure_result_stays_serializable(monkeypatch):
    """Discovery raising must not produce a result that breaks WorkflowJobResponse.

    Regression: the discovery-failure fallback once omitted DiscoveryResult fields,
    making GET /jobs/workflow/{id} return HTTP 500 for any run where discovery failed.
    """
    session = AsyncMock()

    async def fake_tune(_session):
        return _no_op_tuning()

    async def fake_import(_session):
        return {
            "sources_processed": 0,
            "posts_imported": 0,
            "posts_skipped": 0,
            "errors": [],
        }

    async def failing_discovery(_session, limit):
        raise RuntimeError("Claude search timed out.")

    monkeypatch.setattr(workflow, "tune_profiles", fake_tune)
    monkeypatch.setattr(workflow, "run_full_import", fake_import)
    monkeypatch.setattr(workflow, "run_discovery_search", failing_discovery)
    monkeypatch.setattr(workflow, "count_visible_posts", AsyncMock(return_value=0))

    result = await workflow.run_manual_workflow(session, discovery_limit=10)

    # Must validate against the response schema the API serializes with.
    validated = WorkflowRunResult(**result)
    assert validated.discovery.candidates_found == 0
    assert validated.discovery.sources_processed == 0
    assert validated.discovery.posts_skipped == 0
    assert validated.errors == ["Claude search timed out."]
