import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from curated_feeds.api import admin, feedback, jobs, posts, profiles, sources
from curated_feeds.config import settings
from curated_feeds.database import init_db
from curated_feeds.services.scheduler import start_scheduler, stop_scheduler


logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s:%(name)s:%(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="Curated Feeds", version="0.1.0", lifespan=lifespan)

_origins = [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(sources.router)
app.include_router(posts.router)
app.include_router(jobs.router)
app.include_router(feedback.router)
app.include_router(profiles.router)
app.include_router(admin.router)


async def _claude_logged_in() -> bool:
    proc = await asyncio.create_subprocess_exec(
        "claude", "auth", "status",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()
    return proc.returncode == 0


@app.get("/health", tags=["health"])
async def health():
    return {"status": "ok", "claude_logged_in": await _claude_logged_in()}


# Minimal test UI served same-origin at /ui (no CORS needed).
_frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
if _frontend_dir.is_dir():
    app.mount("/ui", StaticFiles(directory=_frontend_dir, html=True), name="ui")
