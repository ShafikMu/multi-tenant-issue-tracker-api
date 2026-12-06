from collections.abc import AsyncGenerator
from typing import Annotated
from uuid import UUID

from fastapi import Depends
from sqlalchemy import func
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from ..core.config import settings

engine = create_async_engine(settings.database_url, echo=False)
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def set_rls_context(
    session: AsyncSession,
    *,
    user_id: UUID,
    organization_id: UUID | None = None,
) -> None:
    await session.exec(select(func.set_config("app.user_id", str(user_id), True)))

    await session.exec(
        select(
            func.set_config(
                "app.organization_id",
                str(organization_id) if organization_id is not None else "",
                True,
            )
        )
    )


SessionDependency = Annotated[AsyncSession, Depends(get_session)]
