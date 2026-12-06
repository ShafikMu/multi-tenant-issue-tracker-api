import asyncio

from arq.worker import async_check_health
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.workers.settings import WorkerSettings


async def check_worker_health() -> None:
    if not settings.worker_database_url:
        raise RuntimeError("WORKER_DATABASE_URL is required for worker health checks")

    redis_status = await async_check_health(
        WorkerSettings.redis_settings,
        WorkerSettings.health_check_key,
    )
    if redis_status != 0:
        raise RuntimeError("ARQ worker heartbeat is missing")

    engine = create_async_engine(
        settings.worker_database_url,
        pool_pre_ping=True,
    )
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT current_user"))
            if result.scalar_one() != "pulseboard_worker":
                raise RuntimeError("Worker health check is not using pulseboard_worker")
            await connection.execute(text("SELECT 1"))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check_worker_health())
