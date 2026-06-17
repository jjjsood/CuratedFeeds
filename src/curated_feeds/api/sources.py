from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from curated_feeds.database import get_db
from curated_feeds.models import Source, SourceStatus
from curated_feeds.schemas import ImportResult, SourceCreate, SourceResponse, SourceUpdate
from curated_feeds.services.pipeline import run_import_for_source

router = APIRouter(prefix="/sources", tags=["sources"])


@router.post("", response_model=SourceResponse, status_code=status.HTTP_201_CREATED)
async def create_source(body: SourceCreate, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(Source).where(Source.url == str(body.url)))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Source URL already exists.")
    # No seed: a new source starts at 0.0 and earns its score from real posts.
    source = Source(url=str(body.url), name=body.name, score=0.0)
    db.add(source)
    await db.commit()
    await db.refresh(source)
    return source


@router.get("", response_model=list[SourceResponse])
async def list_sources(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Source).order_by(Source.score.desc()))
    return result.scalars().all()


@router.get("/{source_id}", response_model=SourceResponse)
async def get_source(source_id: int, db: AsyncSession = Depends(get_db)):
    source = await db.get(Source, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    return source


@router.patch("/{source_id}", response_model=SourceResponse)
async def update_source(source_id: int, body: SourceUpdate, db: AsyncSession = Depends(get_db)):
    source = await db.get(Source, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    if body.name is not None:
        source.name = body.name
    if body.status is not None:
        source.status = body.status
    await db.commit()
    await db.refresh(source)
    return source


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(source_id: int, db: AsyncSession = Depends(get_db)):
    source = await db.get(Source, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    await db.delete(source)
    await db.commit()


@router.post("/{source_id}/import", response_model=ImportResult)
async def import_source(source_id: int, db: AsyncSession = Depends(get_db)):
    source = await db.get(Source, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    if source.status != SourceStatus.active:
        raise HTTPException(status_code=400, detail="Source is not active.")
    imported, skipped, errors = await run_import_for_source(db, source)
    return ImportResult(sources_processed=1, posts_imported=imported, posts_skipped=skipped, errors=errors)
