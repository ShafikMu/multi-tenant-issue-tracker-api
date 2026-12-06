from unittest.mock import AsyncMock

import pytest

from app import main


@pytest.mark.asyncio
async def test_lifespan_closes_redis_and_database_engine(monkeypatch) -> None:
    redis_client = AsyncMock()
    engine = AsyncMock()
    monkeypatch.setattr(main, "redis_client", redis_client)
    monkeypatch.setattr(main, "engine", engine)

    async with main.app.router.lifespan_context(main.app):
        pass

    redis_client.aclose.assert_awaited_once()
    engine.dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_lifespan_disposes_database_even_if_redis_close_fails(
    monkeypatch,
) -> None:
    redis_client = AsyncMock()
    redis_client.aclose.side_effect = RuntimeError("Redis close failed")
    engine = AsyncMock()
    monkeypatch.setattr(main, "redis_client", redis_client)
    monkeypatch.setattr(main, "engine", engine)

    with pytest.raises(RuntimeError, match="Redis close failed"):
        async with main.app.router.lifespan_context(main.app):
            pass

    engine.dispose.assert_awaited_once()
