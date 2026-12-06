from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db.session import engine
from app.dependencies import redis_client
from app.routers.audit_logs import router as audit_logs_router
from app.routers.auth import router as auth_router
from app.routers.comments import router as comments_router
from app.routers.issues import router as issues_router
from app.routers.organizations import router as organizations_router
from app.routers.projects import router as projects_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        try:
            await redis_client.aclose()
        finally:
            await engine.dispose()


app = FastAPI(title="Multi-Tenant Issue Tracker API", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(organizations_router)
app.include_router(projects_router)
app.include_router(issues_router)
app.include_router(comments_router)
app.include_router(audit_logs_router)
