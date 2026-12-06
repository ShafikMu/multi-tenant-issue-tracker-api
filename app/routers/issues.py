from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.core.redis import READ_RATE_LIMIT, WRITE_RATE_LIMIT
from app.core.responses import (
    AUTH_401,
    CONFLICT_409,
    FORBIDDEN_403,
    NOT_FOUND_404,
    RATE_429,
    err_response,
)
from app.db.models.enums import OrgRole
from app.db.session import SessionDependency
from app.dependencies import CurrentUser, require_org_role
from app.schemas.issue import IssueCreate, IssuePublic, IssueUpdate
from app.schemas.pagination import Page, PaginationDependency
from app.services import issue_service

ISSUE_INVALID_422 = err_response(
    status.HTTP_422_UNPROCESSABLE_CONTENT,
    "The assignee must be an active member of the organization",
)

ISSUE_READ_RESPONSES = {
    **AUTH_401,
    **FORBIDDEN_403,
    **NOT_FOUND_404,
    **RATE_429,
}

ISSUE_MUTATION_RESPONSES = {
    **ISSUE_READ_RESPONSES,
    **CONFLICT_409,
    **ISSUE_INVALID_422,
}

router = APIRouter(
    prefix="/organizations/{org_id}/projects/{project_id}/issues",
    tags=["issues"],
)


@router.post(
    "",
    response_model=IssuePublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=ISSUE_MUTATION_RESPONSES,
)
async def create_issue(
    org_id: UUID,
    project_id: UUID,
    payload: IssueCreate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> IssuePublic:
    return await issue_service.create_issue(
        session,
        org_id,
        project_id,
        payload,
        current_user.id,
    )


@router.get(
    "",
    response_model=Page[IssuePublic],
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=ISSUE_READ_RESPONSES,
)
async def list_issues(
    org_id: UUID,
    project_id: UUID,
    session: SessionDependency,
    pagination: PaginationDependency,
) -> Page[IssuePublic]:
    items, total = await issue_service.list_issues(
        session,
        org_id,
        project_id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[IssuePublic](
        items=items,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/{issue_id}",
    response_model=IssuePublic,
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=ISSUE_READ_RESPONSES,
)
async def get_issue(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    session: SessionDependency,
) -> IssuePublic:
    return await issue_service.get_issue_in_project(
        session,
        org_id,
        project_id,
        issue_id,
    )


@router.patch(
    "/{issue_id}",
    response_model=IssuePublic,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=ISSUE_MUTATION_RESPONSES,
)
async def update_issue(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    payload: IssueUpdate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> IssuePublic:
    return await issue_service.update_issue(
        session,
        org_id,
        project_id,
        issue_id,
        payload,
        current_user.id,
    )


@router.delete(
    "/{issue_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.ADMIN)),
    ],
    responses=ISSUE_MUTATION_RESPONSES,
)
async def delete_issue(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    session: SessionDependency,
    current_user: CurrentUser,
) -> None:
    await issue_service.delete_issue(
        session,
        org_id,
        project_id,
        issue_id,
        current_user.id,
    )
