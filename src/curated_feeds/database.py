from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import event, text

from curated_feeds.config import settings

engine = create_async_engine(settings.database_url, echo=False)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


@event.listens_for(engine.sync_engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if engine.url.get_backend_name() == "sqlite":
            rows = await conn.execute(text("PRAGMA table_info(posts)"))
            columns = {row[1] for row in rows}
            if "published_at" not in columns:
                await conn.execute(text("ALTER TABLE posts ADD COLUMN published_at DATETIME"))
                await conn.execute(text("CREATE INDEX ix_posts_published_at ON posts (published_at)"))

            rows = await conn.execute(text("PRAGMA table_info(feedback)"))
            feedback_columns = {row[1] for row in rows}
            if "processed_at" not in feedback_columns:
                await conn.execute(text("ALTER TABLE feedback ADD COLUMN processed_at DATETIME"))
