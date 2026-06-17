from fastapi import APIRouter, HTTPException

from curated_feeds.schemas import ProfileDocument, ProfileUpdate
from curated_feeds.services import profile_store

router = APIRouter(prefix="/profiles", tags=["profiles"])


@router.get("/{name}", response_model=ProfileDocument)
async def get_profile(name: str):
    try:
        content = profile_store.read_profile(name)
    except KeyError:
        raise HTTPException(status_code=404, detail="Profile not found.") from None
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Profile file not found.") from None
    return ProfileDocument(name=name, content=content)


@router.put("/{name}", response_model=ProfileDocument)
async def update_profile(name: str, body: ProfileUpdate):
    try:
        content = profile_store.write_profile(name, body.content)
    except KeyError:
        raise HTTPException(status_code=404, detail="Profile not found.") from None
    return ProfileDocument(name=name, content=content)
