from fastapi import APIRouter, HTTPException, status

from curated_feeds.schemas import (
    DiscoveryJobResponse,
    DiscoveryRequest,
    ImportJobResponse,
    JobSummary,
    WorkflowJobResponse,
    WorkflowRunRequest,
)
from curated_feeds.services.workflow_jobs import (
    JobInProgressError,
    get_job,
    get_workflow_job,
    list_jobs,
    start_discover_job,
    start_import_job,
    start_workflow_job,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=list[JobSummary])
async def list_all_jobs():
    jobs = await list_jobs()
    return [JobSummary(**j) for j in jobs]


@router.post("/import", response_model=ImportJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def trigger_import():
    try:
        job = await start_import_job()
    except JobInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return ImportJobResponse(**job)


@router.get("/import/{job_id}", response_model=ImportJobResponse)
async def import_job_status(job_id: str):
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Import job not found.")
    return ImportJobResponse(**job)


@router.post("/discover", response_model=DiscoveryJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def trigger_discovery(body: DiscoveryRequest | None = None):
    limit = body.limit if body is not None else 10
    try:
        job = await start_discover_job(limit=limit)
    except JobInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return DiscoveryJobResponse(**job)


@router.get("/discover/{job_id}", response_model=DiscoveryJobResponse)
async def discover_job_status(job_id: str):
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Discover job not found.")
    return DiscoveryJobResponse(**job)


@router.post("/workflow", response_model=WorkflowJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def trigger_workflow(body: WorkflowRunRequest | None = None):
    discovery_limit = body.discovery_limit if body is not None else 10
    try:
        job = await start_workflow_job(discovery_limit=discovery_limit)
    except JobInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return WorkflowJobResponse(**job)


@router.get("/workflow/{job_id}", response_model=WorkflowJobResponse)
async def workflow_status(job_id: str):
    job = await get_workflow_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Workflow job not found.")
    return WorkflowJobResponse(**job)
