from apscheduler.schedulers.asyncio import AsyncIOScheduler

from curated_feeds.config import settings
from curated_feeds.database import AsyncSessionLocal
from curated_feeds.services.pipeline import run_full_import

scheduler = AsyncIOScheduler()


async def _scheduled_import() -> None:
    async with AsyncSessionLocal() as session:
        await run_full_import(session)


def start_scheduler() -> None:
    scheduler.add_job(
        _scheduled_import,
        trigger="interval",
        hours=settings.import_interval_hours,
        id="feed_import",
        replace_existing=True,
    )
    scheduler.start()


def stop_scheduler() -> None:
    scheduler.shutdown(wait=False)
