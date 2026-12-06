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
from app.schemas.comment import CommentCreate, CommentPublic, CommentUpdate
from app.schemas.pagination import Page, PaginationDependency
from app.services import comment_service

COMMENT_INVALID_422 = err_response(
    status.HTTP_422_UNPROCESSABLE_CONTENT,
    "The request body must be valid and non-blank",
)

COMMENT_READ_RESPONSES = {
    **AUTH_401,
    **FORBIDDEN_403,
    **NOT_FOUND_404,
    **RATE_429,
}

COMMENT_MUTATION_RESPONSES = {
    **COMMENT_READ_RESPONSES,
    **CONFLICT_409,
    **COMMENT_INVALID_422,
}

router = APIRouter(
    prefix="/organizations/{org_id}/projects/{project_id}/issues/{issue_id}/comments",
    tags=["comments"],
)


@router.post(
    "",
    response_model=CommentPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=COMMENT_MUTATION_RESPONSES,
)
async def create_comment(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    payload: CommentCreate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> CommentPublic:
    return await comment_service.create_comment(
        session,
        org_id,
        project_id,
        issue_id,
        payload,
        current_user.id,
    )


@router.get(
    "",
    response_model=Page[CommentPublic],
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=COMMENT_READ_RESPONSES,
)
async def list_comments(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    session: SessionDependency,
    pagination: PaginationDependency,
) -> Page[CommentPublic]:
    items, total = await comment_service.list_comments(
        session,
        org_id,
        project_id,
        issue_id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[CommentPublic](
        items=items,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/{comment_id}",
    response_model=CommentPublic,
    dependencies=[
        READ_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=COMMENT_READ_RESPONSES,
)
async def get_comment(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    comment_id: UUID,
    session: SessionDependency,
) -> CommentPublic:
    return await comment_service.get_comment_in_issue(
        session,
        org_id,
        project_id,
        issue_id,
        comment_id,
    )


@router.patch(
    "/{comment_id}",
    response_model=CommentPublic,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=COMMENT_MUTATION_RESPONSES,
)
async def update_comment(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    comment_id: UUID,
    payload: CommentUpdate,
    session: SessionDependency,
    current_user: CurrentUser,
) -> CommentPublic:
    return await comment_service.update_comment(
        session,
        org_id,
        project_id,
        issue_id,
        comment_id,
        payload,
        current_user.id,
    )


@router.delete(
    "/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        WRITE_RATE_LIMIT,
        Depends(require_org_role(OrgRole.MEMBER)),
    ],
    responses=COMMENT_MUTATION_RESPONSES,
)
async def delete_comment(
    org_id: UUID,
    project_id: UUID,
    issue_id: UUID,
    comment_id: UUID,
    session: SessionDependency,
    current_user: CurrentUser,
) -> None:
    await comment_service.delete_comment(
        session,
        org_id,
        project_id,
        issue_id,
        comment_id,
        current_user.id,
    )
