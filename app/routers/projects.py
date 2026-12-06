from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.core.redis import READ_RATE_LIMIT, WRITE_RATE_LIMIT
from app.core.responses import (
    AUTH_401,
    CONFLICT_409,
    FORBIDDEN_403,
    NOT_FOUND_404,
    RATE_429,
)
from app.db.models.enums import OrgRole
from app.db.session import SessionDependency
from app.dependencies import CurrentUser, require_org_role
from app.schemas.pagination import Page, PaginationDependency
from app.schemas.project import ProjectCreate, ProjectPublic, ProjectUpdate
from app.services import project_service

router = APIRouter(prefix="/organizations/{org_id}/projects", tags=["projects"])

PROJECT_READ_RESPONSES = {
    **AUTH_401,
    **FORBIDDEN_403,
    **NOT_FOUND_404,
    **RATE_429,
}

PROJECT_MUTATION_RESPONSES = {
    **PROJECT_READ_RESPONSES,
    **CONFLICT_409,
}


@router.post(
    "",
    response_model=ProjectPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses=PROJECT_MUTATION_RESPONSES,
)
async def create_project(
    org_id: UUID,
    payload: ProjectCreate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> ProjectPublic:
    return await project_service.create_project(
        session,
        org_id,
        payload,
        current_user.id,
    )


@router.get(
    "",
    response_model=Page[ProjectPublic],
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=PROJECT_READ_RESPONSES,
)
async def list_projects(
    org_id: UUID,
    session: SessionDependency,
    pagination: PaginationDependency,
) -> Page[ProjectPublic]:
    items, total = await project_service.list_projects(
        session,
        org_id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[ProjectPublic](
        items=items,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/{project_id}",
    response_model=ProjectPublic,
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=PROJECT_READ_RESPONSES,
)
async def get_project(
    org_id: UUID,
    project_id: UUID,
    session: SessionDependency,
) -> ProjectPublic:
    return await project_service.get_project_in_organization(
        session,
        org_id,
        project_id,
    )


@router.patch(
    "/{project_id}",
    response_model=ProjectPublic,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses=PROJECT_MUTATION_RESPONSES,
)
async def update_project(
    org_id: UUID,
    project_id: UUID,
    payload: ProjectUpdate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> ProjectPublic:
    return await project_service.update_project(
        session,
        org_id,
        project_id,
        payload,
        current_user.id,
    )


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses=PROJECT_MUTATION_RESPONSES,
)
async def delete_project(
    org_id: UUID,
    project_id: UUID,
    session: SessionDependency,
    current_user: CurrentUser,
) -> None:
    await project_service.delete_project(
        session,
        org_id,
        project_id,
        current_user.id,
    )
